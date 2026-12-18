# 構成とIAM

インターネット向けALBが、分離サブネット内のEC2上のHTTPサーバーに転送します。EC2への受信はALBのセキュリティグループからのTCP 8080に限定します。ASGがインスタンスとターゲットのライフサイクルを管理し、NATとSSHを使わずユーザーデータでサーバーを起動します。

## EC2 が稼働中でも ALB が 503 を返す理由

[AWS 構成図（Draw.io）](aws-architecture.drawio) の赤い破線は、Auto Scaling グループ（ASG）とターゲットグループ（TG）の紐付けを示します。

- **正常時**は、ASG が起動した EC2 を TG に自動登録し、ALB が正常なターゲットにリクエストを転送します。
- **障害時**は、`alb-503` シナリオでこの紐付けを解除します。ASG は希望台数を維持しますが、EC2 の登録解除が完了すると TG は空になり、ALB は HTTP 503 を返します。
- **復旧時**は、ASG に元の TG を再度紐付けます。EC2 が再登録され、ヘルスチェックに合格したら、ALB 経由で HTTP 200 と期待する応答本文を確認します。

## 実行に必要な権限

既定では全処理が作業用の `AWS_PROFILE` を共用し、エージェントのセッションにも作業用の権限が適用されます。IAMで権限を分離するには、専用ロールのプロファイルを `AGENT_PROFILE` に指定します。

検証アカウントに、AWS CDKをデプロイする権限、CLIでシナリオを制御する権限、エージェント用権限を割り当てます。IAMポリシーを組む際は、デプロイで出力された対象リソースとアクションごとのリソース指定可否を照合してください。

| 用途 | 許可する操作 |
| --- | --- |
| デプロイ | 対象アカウント・リージョンのCDK bootstrapと、検証スタックのCloudFormation作成・削除 |
| コントローラー | 対象スタックの `cloudformation:DescribeStacks`、本人確認、対象ALB・TG・ASGのDescribe系、`infra status` 用の `ec2:DescribeInstances`、検証ASGの `autoscaling:DetachLoadBalancerTargetGroups` と `autoscaling:AttachLoadBalancerTargetGroups`、障害投入時の残存ターゲット解除用に対象 TG の `elasticloadbalancing:DeregisterTargets` |
| エージェント | 本人確認、対象ALB、リスナー、ルール、TG、EC2、SG、ASGと活動履歴のDescribe系、`cloudwatch:GetMetricStatistics`、対象ASGの `autoscaling:AttachLoadBalancerTargetGroups` と対象TGの `elasticloadbalancing:RegisterTargets`、選択したBedrockプロファイルでのモデル呼び出し |

Bedrockのストリーミング推論には `bedrock:InvokeModelWithResponseStream` を付与します。非ストリーミングを使う場合は `bedrock:InvokeModel` を付与します。Cross-Regionでは、実行元から利用する推論プロファイルと経路上のモデルリソースに対する許可、およびSCPを確認してください。 [推論プロファイルの前提条件](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-profiles-prereq.html)

リソース指定に対応する操作にはスコープを限定したARNを使用します。Describe系などリソース指定に対応しない操作はIAMのリージョン条件とアプリケーションの対象照合を併用します。専用ロールの書き込み権限にIAM変更、リソース作成・削除、シナリオ投入を含めません。 [AWSサービス認可リファレンス](https://docs.aws.amazon.com/service-authorization/latest/reference/reference.html)
