# インターフェース

| 入口 | 入出力 |
| --- | --- |
| `aws-rta models list`、`scenario list` | モデル設定・登録済みシナリオの一覧 |
| `infra status`、`infra probe` | 検証スタックと HTTP の観測。 `probe` は HTTP 200 と期待本文で終了コード 0 |
| `scenario status`、`inject`、`reset` | 独立判定、障害再現、正常化。書き込みコマンドでは明示的な `--allow-change` が必須 |
| `run`、`benchmark` | `run` は投入済みの障害を1モデルで調査。`benchmark` はモデルと反復、計測上限、再開条件を受け取る |
| `report` | 既存の試行 JSON をモデル別に集計し、端末表または PNG/SVG を出力 |
| 検証 EC2 の HTTP `GET /` | 正常時は HTTP 200 と `{"status":"ok","message":"AWS RTA Challenge Completed"}`。公開 ALB を経由して確認 |
| `Scenario` | `existing_fault()`、`inject()`、`verify()`、`reset()`、`prompt()` |
| `run_trial(..., event, save, manual_fault=...)` | コールバックでイベント文字列と試行結果を渡す。`manual_fault=True` では手動または呼び出し側が準備した障害を確認する |
| `load_models(path)`、`summarize(runs)` | モデル別名と検証済み設定の対応、試行結果からモデル別集計 |

ブラウザ向けの操作 API は未実装。試行 JSON の主な項目は `run_id`、`scenario`、`model`、`model_settings`、`success`、時間・使用量・費用・検証結果。CLI 保存では `schedule` と `limits` を追加する。CSV は同じレコードの一部のみを出力する。
