# ビルドと検証手順

Python 3.12以上、uv、Node.jsを使用する。実行はリポジトリルートから。依存は `uv sync --locked` で揃える。以下の確認はAWS認証を要求しない。HTTPテストはループバックへのバインドを使用する。

```bash
uv build --wheel --out-dir results/web-build-check
uv run --locked ruff check src infra tests
uv run --locked mypy src infra
node --check src/aws_rta/web_ui/app.js
uv run --locked pytest tests/test_web.py -m 'not integration'
uv run --locked pytest tests -m 'not integration'
```

wheelに `aws_rta/web_ui/` のHTML、CSS、JavaScriptが含まれていることを確認する。キャッシュが書き込み不可の場合は、書き込み可能なuvキャッシュで実行する。デモ用のAWS設定と起動はコード概要を参照する。
