# ビルド手順

ワークスペースで Python 3.12以上、uv、Node.jsを利用する。依存関係は `uv sync --locked` で揃える。キャッシュの書き込み制限がある環境ではワークスペース内に `UV_CACHE_DIR`、`MPLCONFIGDIR`、`npm_config_cache` を設定し、必要に応じて `JSII_RUNTIME_PACKAGE_CACHE=disabled` とする。

- パッケージ生成は `uv build --wheel`。
- オフライン試験は `uv run pytest tests -m "not integration"`。
- 静的検証は `uv run ruff check src infra tests` と `uv run mypy src infra`。
- CDKは `infra/` から `npx --yes --package aws-cdk cdk synth --no-lookups --quiet`。
- AWS認証と統合テストはREADME記載の明示実行。通常の検証にはAWS認証が不要。
