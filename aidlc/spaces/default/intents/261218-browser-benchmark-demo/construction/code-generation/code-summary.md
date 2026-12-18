# ブラウザ版ベンチマークの実装

## 起動

既存のAWS認証とCDKセットアップを済ませ、同じ条件の独立した検証スタックをモデルごとに作成する。`infra/` で `STACK_NAME=AwsIncidentRtaErgo cdk deploy --profile "$AWS_PROFILE" -c instanceType=t3.micro` を実行し、Sonnet・Opus用もスタック名を変えてデプロイする。

リポジトリルートから起動する。

```bash
uv run --locked aws-rta web \
  --stack ergo=AwsIncidentRtaErgo \
  --stack sonnet=AwsIncidentRtaSonnet \
  --stack opus=AwsIncidentRtaOpus \
  --runs 1
```

`http://127.0.0.1:8000` を開き、モデルを2つ以上選び「ベンチマークを開始」を押す。全モデルの試行と正常化が終わると、結果が自動表示される。中断後は同じモデル設定・スタック割当・実行上限でサーバーを起動し、「未完了の試行を再開」を押す。直近の状態は既定で `results/web-benchmark.json` に保存する。

## 主な変更

- `src/aws_rta/cli.py` にローカルWebサーバーの起動コマンドを追加した。
- `src/aws_rta/web_benchmark.py` は検証スタックの重複を拒否し、既存の試行処理を並列実行する。試行結果と正常化の必要性を原子的に保存し、クラッシュ後は必要な正常化から再開する。
- `src/aws_rta/web.py` と `web_ui/` は開始・再開のAPIと日本語の画面を提供する。開始・再開は同一オリジンに限定する。
- `tests/test_web.py` は同時実行、重複拒否、クラッシュ復旧、結果集計、ループバックのHTTP応答とオリジン制限を検証する。

## 検証

- 変更前はオフライン60件成功、1件対象外。変更後は72件成功、AWS統合1件対象外。
- Ruff、mypy、JavaScriptの構文検査に合格。
- 実ブラウザ用の模擬サーバーは起動したが、ブラウザ操作ツールがタイムアウトした。画面の提供とデータ契約はHTTPテストで確認した。実AWSでの試行は未実施。
