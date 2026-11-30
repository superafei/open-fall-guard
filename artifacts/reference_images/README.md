# AI 辅助识别参考图目录（Reference Images）

把有助于 AI 准确区分“正常居家场景”和“真实跌倒”的照片放到这里（支持 `.jpg`、`.jpeg`、`.png`），云端每次调用 Bedrock 时会自动附带这些参考图。

## 推荐目录放法

- `shared/`：所有摄像头共用的参考图（例如家里宠物、常见家具/地毯）。
- `<device_id>/`：某个具体房间的正常环境照（例如 `living-room-01/sofa-normal.jpg`、`living-room-01/empty-floor.jpg`）。
- `false-positives/<device_id>/`：当你在告警确认页点击 **“误报”** 并授权后，系统会自动把该误报截图存到云端此目录，持续减少同类误报；你也可以随时手动删掉不需要的图。

## 上传到云端

```bash
./scripts/sync_artifacts.sh <你的 EventsBucketName>
```

> 建议每个房间保留 2–4 张最具代表性的参考图即可。系统默认每次最多向 AI 附带 4 张参考图（优先该房间最近的授权误报图和房间基准图），以保持响应速度与每月 US\$1–2 的低成本。
