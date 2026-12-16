# テスト実行手順

Python 3.12以上を使用し、`uv sync --locked` で依存関係をそろえる。pytestの既定のテストから実AWSの統合テストを除外する。

```bash
uv run pytest tests -m "not integration"
uv run ruff check src infra tests
uv run mypy src infra
```

CDK CLIで `infra` から `cdk synth` を実行する。CDKテストには固定のアカウントIDとリージョン、AWS操作テストにはStubber、Bedrockにはテストダブルを使用する。レポートのテストデータは一時ディレクトリ内で作成する。要件ごとに検証を設け、各コンポーネントの正常系をカバーする。実AWS統合テストは設定後に明示実行する。
