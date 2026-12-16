# 手動デプロイの構成

実行対象は専用検証アカウントの `AwsIncidentRta` スタック。実行者はREADMEに従い、アカウント、リージョン、プロファイルを選択する。

1. ローカルで `uv sync --locked`、pytest、Ruff、mypyを実行する。
2. `infra/` で `cdk synth` を実行し、テンプレートとOutputsを確認する。
3. 必要な場合に実行者が `cdk bootstrap` を実行する。続いて `cdk deploy AwsIncidentRta` を実行し、変更内容を確認する。
4. `uv run aws-rta scenario status alb-503` で正常状態を確認する。
5. ベンチマークを行う場合は、別途、実行者が `--allow-change` を付けて開始する。

開始条件は実行者の明示操作。GitのイベントやCIからAWSへ接続する設定は対象外。
