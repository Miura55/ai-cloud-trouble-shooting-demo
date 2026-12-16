# 復旧手順

1. CDKの更新に失敗した場合は、対象アカウントとスタックを再確認し、CloudFormationのイベントとロールバック状態を確認する。進行中の場合は終了を待つ。
2. 更新済みの構成を戻す場合は、直前に検証したソースとロックファイルに対応するCDKテンプレートを用い、変更内容を確認してから利用者が再デプロイする。
3. ベンチマーク中断後は、試行が終了してから `uv run aws-rta scenario status alb-503` を確認する。必要なら同じ対象で `uv run aws-rta scenario reset alb-503 --allow-change` を実行し、HTTPとASG関連付けが戻ったことを確認する。
4. 検証環境を廃止する場合は、実行者がREADMEの対象確認と `cdk destroy AwsIncidentRta` を実行する。
