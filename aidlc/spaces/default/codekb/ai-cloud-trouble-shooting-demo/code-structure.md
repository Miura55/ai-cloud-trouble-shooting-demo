# コード構造

| パス | 役割 |
| --- | --- |
| `src/aws_rta/` | パッケージ本体。Typer の入口、ベンチマークと集計、計測付きエージェント、環境とシナリオ、設定検証。モジュール別の責務は [コンポーネント一覧](component-inventory.md) を参照 |
| `config/models.yaml` | モデル別名、推論設定と単価の初期値 |
| `infra/` | CDK の実行設定とアプリケーション。構成定義は `stacks/alb_stack.py` |
| `tests/` | pytest によるオフライン動作、CDK 構成、AWS 統合テスト |
| `docs/` と `README.md` | 実演手順、権限と構成、計測方法 |
| `pyproject.toml` と `uv.lock` | パッケージ入口と開発ツールの設定、依存の固定 |

`Scenario` は操作契約を定義し、`SCENARIOS` が実装を選ぶ。環境ハンドルは不変の dataclass、モデル設定は Pydantic、試行結果は辞書のリストで表現する。
