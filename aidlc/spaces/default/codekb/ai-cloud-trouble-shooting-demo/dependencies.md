# 依存関係

| 境界 | 依存先 |
| --- | --- |
| ローカル CLI | モデル設定、環境、シナリオ、試行ランナー、レポート |
| 試行ランナー | シナリオ、計測付き Strands エージェント、ローカル JSON/CSV |
| AWS 環境 / シナリオ | STS、CloudFormation 出力、ELBv2、Auto Scaling、ALB の HTTP 応答。CLI の状態表示は EC2 も照会 |
| エージェント | Bedrock、ELBv2、EC2、Auto Scaling、CloudWatch と ALB の HTTP 応答 |
| CDK | CloudFormation 上の専用検証スタック。実行側との接点はスタックタグ、出力キー、リソース構成 |
| ファイル | モデル YAML、試行結果 JSON/CSV、生成グラフ。永続データベースや外部ジョブキューは未導入 |

AWS のプロファイル・リージョン・スタック名は実行環境から選ばれる。エージェント用の別プロファイルは任意で、同じアカウントであることを照合する。ライブラリのバージョンは [技術スタック](technology-stack.md) を参照。
