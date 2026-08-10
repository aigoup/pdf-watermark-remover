#!/usr/bin/env python3
"""imgwm — 图片内烧录式半透明水印去除 (burned-in image watermark remover)

与 wmrm.py 互补：wmrm 处理 PDF 里作为独立对象的水印（图层/文字/图片/Form），
本模块处理**已经烧进像素**的半透明水印（微信文章图、短视频截图等常见）。

原理：
  水印是白色半透明叠加      obs = (1-α)·orig + 255·α
  1) 用 α 模板在四角做多尺度匹配定位（水印通常紧贴某一角，尺寸/位置会浮动）
  2) 在候选位置用「文字蒙版补绘出底图」精确解出强度系数 k（无水印时 k≈0，可靠排除）
  3) 反解混合还原底层像素；文字笔画（α 高、数值不稳）改用 inpaint 补绘

用法:
  python3 imgwm.py scan   图片或目录 --template dearhans
  python3 imgwm.py clean  图片或目录 -o 输出目录 --template dearhans
  python3 imgwm.py learn  样张目录 -o templates/xxx.npy      # 从新水印学模板
"""
import argparse, os, sys, json, glob
import numpy as np
try:
    import cv2
except ImportError:
    sys.exit("需要 opencv：  python3 -m pip install opencv-python-headless")

_LAMA = None
def _lama():
    """惰性加载 LaMa 模型，强制 CPU（map_location='cpu'，绕开该库在纯 CPU 机器上
    torch.jit.load 时仍尝试分配 CUDA 张量而崩溃的问题）。"""
    global _LAMA
    if _LAMA is None:
        try:
            import torch
            from simple_lama_inpainting.utils import download_model, prepare_img_and_mask
        except ImportError:
            sys.exit("需要 LaMa 修补引擎：  python3 -m pip install torch simple-lama-inpainting")
        model_path = os.environ.get("LAMA_MODEL") or download_model(
            os.environ.get("LAMA_MODEL_URL",
                "https://github.com/enesmsahin/simple-lama-inpainting/releases/download/v0.1.0/big-lama.pt"))
        model = torch.jit.load(model_path, map_location="cpu")
        model.eval()
        _LAMA = (model, prepare_img_and_mask)
    return _LAMA

def lama_inpaint(bgr, mask):
    """用 LaMa 深度模型修补（比 cv2.inpaint 干净得多）。bgr: uint8 HxWx3, mask: uint8 HxWx1 (0/255)."""
    import torch
    from PIL import Image
    model, prep = _lama()
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    image, m = prep(Image.fromarray(rgb), Image.fromarray(mask), torch.device("cpu"))
    with torch.inference_mode():
        res = model(image, m)
    res = res[0].permute(1, 2, 0).detach().cpu().numpy()
    res = np.clip(res * 255, 0, 255).astype(np.uint8)[:bgr.shape[0], :bgr.shape[1]]
    return cv2.cvtColor(res, cv2.COLOR_RGB2BGR)

HERE = os.path.dirname(os.path.abspath(__file__))
SCALES = [0.60,0.65,0.70,0.75,0.80,0.85,0.90,0.95,1.00,1.05,1.10,1.15,1.20]
EXTS = (".jpg",".jpeg",".png",".webp",".bmp")

def load_template(name):
    p = name if os.path.isfile(name) else os.path.join(HERE,"templates",f"{name}.npy")
    if not os.path.isfile(p): sys.exit(f"找不到模板: {p}")
    return np.clip(np.load(p).astype(np.float32),0,1)

def imread(p):
    return cv2.imdecode(np.fromfile(p,dtype=np.uint8), cv2.IMREAD_COLOR)
def imwrite(p,img):
    ext=os.path.splitext(p)[1] or ".jpg"
    ok,buf=cv2.imencode(ext,img,[int(cv2.IMWRITE_JPEG_QUALITY),95])
    if ok: buf.tofile(p)
    return ok

def _field(gray):
    g=gray.astype(np.float32)
    bg=cv2.morphologyEx(g,cv2.MORPH_OPEN,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(41,41)))
    bg=cv2.GaussianBlur(bg,(0,0),9)
    return np.clip((g-bg)/np.maximum(255.0-bg,1.0),0,1).astype(np.float32)

def _k_exact(img,x,y,a):
    th,tw=a.shape
    if y<0 or x<0 or y+th>img.shape[0] or x+tw>img.shape[1]: return 0.0
    sel=a>0.40
    if sel.sum()<150: return 0.0
    reg=img[y:y+th,x:x+tw].astype(np.float32)
    m=cv2.dilate((sel*255).astype(np.uint8),np.ones((3,3),np.uint8),1)
    bg=cv2.inpaint(img[y:y+th,x:x+tw],m,6,cv2.INPAINT_TELEA).astype(np.float32)
    num=(reg-bg).mean(axis=2)[sel]; den=((255.0-bg).mean(axis=2)*a)[sel]
    ok=den>10
    return float(np.median(num[ok]/den[ok])) if ok.sum()>=120 else 0.0

def find(img, A0):
    h,w=img.shape[:2]
    D=_field(cv2.cvtColor(img,cv2.COLOR_BGR2GRAY))
    cands=[]
    for s in SCALES:
        a=np.clip(cv2.resize(A0,None,fx=s,fy=s,interpolation=cv2.INTER_CUBIC),0,1)
        th,tw=a.shape
        if th>=h*0.85 or tw>=w*0.95: continue
        at=np.where(a>0.40,a,0).astype(np.float32); ss=float((at*at).sum())
        if ss<1e-6: continue
        XS=max(40,int(0.06*w)); YS=int(0.24*h)
        for cx in (0,1):
            x0=0 if cx==0 else max(0,w-tw-XS); x1=min(w-tw,XS) if cx==0 else w-tw
            for cy in (0,1):
                y0=0 if cy==0 else max(0,h-th-YS); y1=min(h-th,YS) if cy==0 else h-th
                if x1<x0 or y1<y0: continue
                win=D[y0:y1+th, x0:x1+tw]
                if win.shape[0]<th or win.shape[1]<tw: continue
                r=cv2.matchTemplate(win,at,cv2.TM_CCORR)
                _,mx,_,loc=cv2.minMaxLoc(r)
                cands.append((float(mx)/ss,s,x0+loc[0],y0+loc[1],a))
    if not cands: return None
    best=None
    for _,s,x,y,a in sorted(cands,key=lambda c:-c[0])[:10]:
        k=_k_exact(img,x,y,a)
        if best is None or k>best[0]: best=(k,s,x,y,a)
    return best

def strip(img, A0, k_min=0.55, ink=0.12, engine="lama"):
    r=find(img,A0)
    if r is None: return img,{"applied":False,"k":0.0}
    k,s,x,y,a=r; h,w=img.shape[:2]
    corner=("top" if y<h/2 else "bottom")+("-left" if x<w/2 else "-right")
    info={"k":round(k,3),"scale":s,"corner":corner,
          "box":[int(x),int(y),int(a.shape[1]),int(a.shape[0])],"applied":False}
    if k<k_min: return img,info
    ke=float(np.clip(k,0,1.3)); A=np.clip(a*ke,0,0.96); th,tw=a.shape
    reg=img[y:y+th,x:x+tw].astype(np.float32); A3=A[...,None]
    out=np.clip((reg-255.0*A3)/np.maximum(1.0-A3,4e-2),0,255)
    res=img.copy(); res[y:y+th,x:x+tw]=out.astype(np.uint8)
    # ink 阈值低+膨胀大：把书法笔画的抗锯齿边缘也一并交给 LaMa 重绘，
    # 否则细笔画边缘留在解析反解区会有残影(实测验证过)。
    m_full=np.zeros((h,w),np.uint8); m_full[y:y+th,x:x+tw]=((a>=ink)*255).astype(np.uint8)
    if m_full.any():
        m_full=cv2.dilate(m_full,np.ones((9,9),np.uint8),iterations=2)
        if engine=="lama":
            pad=48
            cx0,cy0=max(0,x-pad),max(0,y-pad)
            cx1,cy1=min(w,x+tw+pad),min(h,y+th+pad)
            crop=res[cy0:cy1,cx0:cx1]; mcrop=m_full[cy0:cy1,cx0:cx1]
            fixed=lama_inpaint(crop,mcrop)
            res[cy0:cy1,cx0:cx1]=fixed
        else:
            res=cv2.inpaint(res,m_full,6,cv2.INPAINT_TELEA)
    info["applied"]=True
    return res,info

def collect(target):
    if os.path.isdir(target):
        out=[]
        for r,_,fs in os.walk(target):
            out+= [os.path.join(r,f) for f in fs if f.lower().endswith(EXTS)]
        return sorted(out)
    return [target] if target.lower().endswith(EXTS) else []

def cmd_scan(args):
    A0=load_template(args.template)
    for p in collect(args.target):
        im=imread(p)
        if im is None: continue
        r=find(im,A0)
        if not r: print(f"  --    {p}"); continue
        k,s,x,y,a=r
        print(f"  k={k:5.2f} scale={s:.2f} @({x},{y}) {a.shape[1]}x{a.shape[0]}  {p}")

def cmd_clean(args):
    A0=load_template(args.template)
    files=collect(args.target)
    n_ok=n_skip=0; log=[]
    for p in files:
        im=imread(p)
        if im is None: continue
        out,info=strip(im,A0,k_min=args.k_min,ink=args.ink,engine=args.engine)
        rel=os.path.relpath(p,args.target) if os.path.isdir(args.target) else os.path.basename(p)
        dst=os.path.join(args.out,rel)
        os.makedirs(os.path.dirname(dst),exist_ok=True)
        imwrite(dst,out)
        info["file"]=rel; log.append(info)
        if info["applied"]: n_ok+=1
        else: n_skip+=1
        if args.verbose: print(f"  {'去除' if info['applied'] else '未检出'} k={info['k']:.2f}  {rel}")
    os.makedirs(args.out,exist_ok=True)
    with open(os.path.join(args.out,"_watermark-log.json"),"w",encoding="utf-8") as f:
        json.dump(log,f,ensure_ascii=False,indent=1)
    print(f"完成：{len(files)} 张，去除 {n_ok}，未检出 {n_skip} -> {args.out}")

def cmd_learn(args):
    """从一批含同一水印的图学 alpha 模板（需背景较均匀的样张效果最好）"""
    A0=load_template(args.base) if args.base else None
    if A0 is None: sys.exit("learn 需要 --base 提供初始模板作对齐参考")
    TH,TW=A0.shape; acc=np.zeros((TH,TW),np.float32); n=0
    for p in collect(args.target):
        im=imread(p)
        if im is None: continue
        r=find(im,A0)
        if not r: continue
        k,s,x,y,a=r
        if k<args.k_min: continue
        th,tw=a.shape
        reg=im[y:y+th,x:x+tw].astype(np.float32)
        m=cv2.dilate(((a>0.10)*255).astype(np.uint8),np.ones((5,5),np.uint8),1)
        bg=cv2.inpaint(im[y:y+th,x:x+tw],m,9,cv2.INPAINT_TELEA).astype(np.float32)
        est=np.clip(((reg-bg)/np.maximum(255.0-bg,1.0)).mean(axis=2),0,1)
        acc+=cv2.resize(est,(TW,TH),interpolation=cv2.INTER_CUBIC)/max(k,1e-3); n+=1
        if n>=args.max_samples: break
    if n<5: sys.exit(f"高置信样本不足({n})，无法学习")
    R=np.clip(acc/n,0,1); R=cv2.GaussianBlur(R,(3,3),0); R[R<0.02]=0
    np.save(args.out,R); print(f"用 {n} 个样本学得模板 -> {args.out}")

def main():
    ap=argparse.ArgumentParser(description="图片烧录式水印去除")
    sub=ap.add_subparsers(dest="cmd",required=True)
    def common(s):
        s.add_argument("target"); s.add_argument("--template",default="dearhans")
    s=sub.add_parser("scan",help="只检测不修改"); common(s); s.set_defaults(func=cmd_scan)
    c=sub.add_parser("clean",help="去除水印并输出"); common(c)
    c.add_argument("-o","--out",required=True); c.add_argument("--k-min",type=float,default=0.55)
    c.add_argument("--ink",type=float,default=0.12); c.add_argument("-v","--verbose",action="store_true")
    c.add_argument("--engine",choices=["lama","telea"],default="lama",
                   help="笔画修补引擎：lama=深度模型(推荐,需torch) telea=传统算法(快但涂抹感重)")
    c.set_defaults(func=cmd_clean)
    l=sub.add_parser("learn",help="从样张学习新水印模板")
    l.add_argument("target"); l.add_argument("--base",default="dearhans")
    l.add_argument("-o","--out",required=True); l.add_argument("--k-min",type=float,default=0.85)
    l.add_argument("--max-samples",type=int,default=40); l.set_defaults(func=cmd_learn)
    a=ap.parse_args(); a.func(a)

if __name__=="__main__":
    main()
