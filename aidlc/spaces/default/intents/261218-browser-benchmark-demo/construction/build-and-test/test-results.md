# テスト結果

| 確認 | 結果 |
| --- | --- |
| `uv build --wheel --out-dir results/web-build-check` | 成功。wheelに `index.html`、`app.js`、`style.css` の3点が同梱されている |
| `uv run --locked pytest tests/test_web.py -m 'not integration'` | 12件成功 |
| `uv run --locked pytest tests -m 'not integration'` | 72件成功、失敗0件、AWS統合テスト1件を選択対象外 |
| Ruff、mypy、`node --check src/aws_rta/web_ui/app.js` | すべて成功 |
| `aws-rta web --help`、`git diff --check` | 成功 |

変更前のオフラインテストは60件成功。変更後も既存の60件が通り、ブラウザ版の12件を確認した。確認までの構成はPython 3.13.3、pytest 9.2.0。カバレッジの数値下限は設定されていない。画面と比較用のデータはHTTPテストで確認し、JavaScriptはNodeで構文を確認した。ブラウザ操作ツールがタイムアウトしたため実ブラウザの操作は未確認。実AWSの変更やモデル呼び出しを伴う試験は実施していない。
