# 検証結果

| チェック | 終了コード | 実行結果 |
| --- | --- | --- |
| `uv build --wheel` | 0 | `dist/aws_incident_response_rta-0.1.0-py3-none-any.whl` |
| `uv run pytest tests -m "not integration"` | 0 | 17成功、0失敗、1件除外、42.19秒 |
| `uv run ruff check src infra tests` | 0 | 全チェック成功 |
| `uv run mypy src infra` | 0 | 12ソース、エラーなし。型注釈のない関数本体は既定設定の検査対象外 |
| `npx --yes --package aws-cdk cdk synth --no-lookups --quiet` | 0 | `infra/cdk.out/AwsIncidentRta.template.json` を生成。ASG希望台数の再適用と未設定の機能フラグについて警告 |
| 要件トレーサビリティ | 0 | 12件に対応先あり |

カバレッジ率はこの実行では採取していない。AWSへのデプロイ、有料の推論呼び出し、ライブ統合試験は未実施。

## Target Verification Matrix

| Target ID | Source | Expected | Actual | Evidence | Owning Stage | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| BUILD | FR1、NFR3 | wheelとCDKテンプレートを生成 | 両方成功 | test-results.md | Build and Test | Met |
| OFFLINE | FR1〜FR9、NFR1〜NFR3、Testing Contract | ローカルのテストが成功し、実AWS統合試験を分離する | 17成功、実AWS1件除外 | test-results.md | Build and Test | Met |
| STATIC | NFR3 | Ruffと型チェックの終了コード0 | 両方0 | test-results.md | Build and Test | Met |
| TRACE | 要件一覧 | 対応先のない要件0件 | 12件中0件 | cross-unit-traceability.md | Build and Test | Met |
