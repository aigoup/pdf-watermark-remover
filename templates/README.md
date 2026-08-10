# templates/

`imgwm.py` 用到的 α 水印模板（`.npy` 文件）存放目录。

**这个目录里不附带任何现成模板。** 水印模板是从具体某个客户/供应商的真实水印样本里学出来的
（logo、文字排布、配色都是对方的品牌资产），公开分发即等于发布一个针对该品牌的现成去水印工具，
所以不随仓库提交（见根目录 `.gitignore` 的 `templates/*.npy`）。

## 生成你自己的模板

对着你自己有权处理的一批图片（同一水印、含至少几张背景干净的样本）：

```bash
python3 imgwm.py learn 样张目录/ --base <已有模板名> -o templates/<你的模板名>.npy
```

`--base` 用于对齐定位，第一次没有任何模板时，可以先手工在一张图上量出水印的大致框，
构造一个简单的初始 alpha（矩形块）作为 `--base`，学出来的模板会自动收敛到真实形状。

完整方法论、算法原理、踩过的坑，见 [`docs/IMAGE-WATERMARK-REMOVAL.md`](../docs/IMAGE-WATERMARK-REMOVAL.md)。
