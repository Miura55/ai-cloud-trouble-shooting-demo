# Amazon Ergo vs Claude — AWS障害対応RTA

同じALB 503障害をAmazon Ergo、Claude Sonnet 4.6、Claude Opus 4.6に提示し、復旧時間、成功率、推論料金を比較するLT向けベンチマークです。

## 検証環境の AWS 構成

[![利用者から ALB を経由して EC2 に届く HTTP 通信と、Auto Scaling グループによるターゲット登録](docs/aws-architecture.png)](docs/aws-architecture.png)

**青い実線**は HTTP リクエストの経路、**赤い破線**は Auto Scaling グループ（ASG）とターゲットグループ（TG）の紐付けです。デモではこの紐付けを解除します。TG が空になると、EC2 が稼働中でも ALB は HTTP 503 を返します。

[障害と復旧の仕組み・必要な IAM 権限](docs/architecture.md)

## ベンチマークの実行フロー

```mermaid
flowchart TD
    CLI[ローカル CLI] --> Runner[比較ランナー]
    Runner --> Agent[Strands エージェント]
    Agent --> Bedrock[Amazon Bedrock]
    Agent --> Tools[共通 AWS ツール]
    Runner --> Scenario[障害シナリオ]
    Runner --> Verifier[独立 Verifier]
    Tools --> Sandbox[ALB と EC2 Auto Scaling]
    Scenario --> Sandbox
    Verifier --> Sandbox
    Runner --> Reports[JSON CSV グラフ]
```

CLIが障害投入と独立判定を制御します。StrandsエージェントはBedrockに接続し、共通ツールを通じて検証ALBとAuto Scalingを調査・修復します。ランナーが結果を保存します。

## ローカル開発

Python 3.12以上、uv、Node.js、AWS CDK CLIを用意します。AWS側ではCloudFormation、VPC、EC2、Auto Scaling、Elastic Load Balancing、CloudWatch、STS、Bedrockを使用します。

```bash
uv sync --locked
uv run aws-rta models list
uv run aws-rta scenario list
uv run pytest tests -m "not integration"
uv run ruff check src infra tests
uv run mypy src infra
```

`config/models.yaml` でモデル、リージョン、推論プロファイル、出力上限、推論パラメータと料金を設定します。初期設定はGlobal Cross-Region推論です。利用可能なプロファイルとリージョン、料金を実行前に確認してください。 [モデル一覧](https://docs.aws.amazon.com/bedrock/latest/userguide/model-cards.html) · [Bedrock料金](https://aws.amazon.com/bedrock/pricing/)

## AWS認証と手動デプロイ

### 1. 作業用プロファイルと検証先を設定する

専用の検証アカウントを使い、CDK、CLI、エージェントで作業用の `AWS_PROFILE` を共用します。設定済みなら例の `export AWS_PROFILE` は省略できます。エージェントの権限を分ける場合のみ、同じアカウントの別プロファイルを `AGENT_PROFILE` に指定してください。環境変数は [設定例](.env.example) を参照してください。次はBashの例です。

```bash
export AWS_PROFILE='my-work-profile'
export AWS_REGION='ap-northeast-1'
```

`aws-rta` は実行時の認証情報から STS でアカウント ID を取得します。プロファイルを切り替えると対象アカウントも変わります。操作先を固定したい場合は、任意で `AWS_ACCOUNT_ID` を設定できます。設定値と STS の応答が異なる場合、`aws-rta` は処理を中止します。この照合は CDK コマンドには適用されません。

### 2. CloudFormation テンプレートを確認する

リポジトリのルートから `infra` に移動します。以降の CDK コマンドはこのディレクトリで実行します。

```bash
cd infra
cdk synth --profile "$AWS_PROFILE"
```

### 3. 初回のみ CDK のデプロイ環境を準備する

対象のアカウントとリージョンで `cdk bootstrap` を実行済みなら、手順4に進んでください。

```bash
cdk bootstrap --profile "$AWS_PROFILE"
```

### 4. スタックをデプロイする

スタックは1つなので、名前の指定は不要です。

```bash
cdk deploy \
  --profile "$AWS_PROFILE" \
  -c instanceType=t3.micro \
  --outputs-file cdk-outputs.json
```

成功したら、リポジトリのルートに戻ります。

```bash
cd ..
```

デプロイ資格情報とランタイム権限の分け方は [IAMと構成](docs/architecture.md) を参照してください。

### ブラウザデモ用の3スタックをまとめてデプロイする

CDKセットアップ済みの環境で、Node.js 24を使い、リポジトリのルートから次の1コマンドを実行します。

```bash
(cd infra && npx --yes aws-cdk@2.1151.0 deploy --all --profile "$AWS_PROFILE" -c benchmark=true)
```

`benchmark=true` を指定すると、Ergo、Sonnet、Opusにそれぞれ専用の検証スタックが作られます。デプロイ後、同じAWSプロファイルとリージョンでブラウザ版を起動します。

```bash
uv run --locked aws-rta web \
  --stack ergo=AwsIncidentRtaErgo \
  --stack sonnet=AwsIncidentRtaSonnet \
  --stack opus=AwsIncidentRtaOpus
```

`http://127.0.0.1:8000` を開きます。前回と同じスタック名で中断した実行を引き継ぐ場合は、起動時に前回の状態ファイルを `--state-file` で指定し、画面で再開します。

Web UI の状態は、起動ディレクトリにかかわらずプロジェクト直下の `results/web-benchmark.json` に保存されます。CLI のベンチマーク結果とグラフも、既定では同じ `results/` 内に保存されます。保存先は `--state-file` または `--output` で変更できます。

画面の「結果をリセット」で保存済みの結果と再開情報を削除できます。実行中はリセットできません。検証環境は変更されないため、中断した実行を削除する場合は必要に応じて環境の状態を確認してください。

## 障害シナリオと比較

### インフラの状態を一覧で確認する

```bash
uv run aws-rta infra status
```

検証スタックの ALB、ASG の現在台数と希望台数、EC2、ターゲットグループ（TG）との紐付け、ターゲットごとの状態、HTTP 応答を表示します。障害投入前後や復旧後に繰り返し実行できます。AWS リソースの変更や Bedrock の呼び出しは行いません。

障害時は ALB が `active`、EC2 が `running` でも、`ASG → TG` が `detached` になり、HTTP 503 が返ります。`unreachable` は HTTP 応答を取得できなかったことを示します。

### ALB に直接アクセスする

```bash
uv run aws-rta infra probe
```

CloudFormation の出力 `AlbEndpoint` を ALB の DNS 名と照合し、実行端末からその URL に HTTP GET を送ります。正常時は次のように表示されます。

```text
GET http://example.ap-northeast-1.elb.amazonaws.com
HTTP 200
{"status": "ok", "message": "AWS RTA Challenge Completed"}
```

HTTP 200 で本文も一致すれば終了コードは 0 です。HTTP 503、接続失敗、本文不一致などは終了コード 1 です。ベンチマークの説明中にも別の端末で確認できます。

### 正常状態を確認する

```bash
uv run aws-rta scenario status alb-503
```

次のように **5項目すべてが `true`** なら、障害を投入できる状態です。

```json
{
  "http_200": true,
  "expected_response": true,
  "asg_attached": true,
  "healthy_target": true,
  "expected_topology": true
}
```

ALB はターゲットグループを通じて EC2 にリクエストを転送します。Auto Scaling Group（ASG）は EC2 を管理し、ターゲットグループへの登録と解除を行います。

| 項目 | `true` になる条件 |
|---|---|
| `http_200` | ALB にアクセスすると HTTP 200 が返る |
| `expected_response` | レスポンスの JSON が `{"status": "ok", "message": "AWS RTA Challenge Completed"}` と一致する |
| `asg_attached` | ASG に対象のターゲットグループが紐付いている |
| `healthy_target` | 対象のターゲットグループに、ヘルスチェックが正常な ASG 配下の EC2 が1台以上ある |
| `expected_topology` | ASG に紐付くターゲットグループが対象の1つだけで、登録されたすべてのターゲットがその ASG に属している |

`alb-503` では、ASG からターゲットグループを切り離して HTTP 503 を発生させます。切り離しとターゲットの登録解除が完了すると、通常は5項目すべてが `false` になります。反映中は項目ごとに値が変わるタイミングが異なります。

**制限時間内に5項目すべてが `true` に戻り、最終確認でも維持できていれば `SUCCESS` です。** 例えば、EC2 を直接登録して HTTP 200 が返るようになっても、ASG とターゲットグループの紐付けが切れたままなら、`asg_attached` と `expected_topology` は `false` のままです。

追加操作の有無は JSON・CSV の `no_unnecessary_changes` に記録します。追加操作があっても復旧の判定や成功率には影響しません。

### 手動で障害を投入する

単体デモでは、先に障害を手動で投入します。投入済みなら状態確認だけ行ってください。

```bash
uv run aws-rta scenario inject alb-503 --allow-change
```

```bash
uv run aws-rta scenario status alb-503
```

### 1モデルで復旧を試す

`run` は ASG にターゲットグループがなく、ALB が HTTP 503 を返している場合、そのまま調査を開始します。条件を満たさない場合は環境を変更せずに終了します。

```bash
uv run aws-rta run \
  --scenario alb-503 \
  --model ergo \
  --allow-change
```

結果の料金は、Bedrock から取得した使用量と `config/models.yaml` の100万トークンあたりの単価で計算した推定額です。インフラ費用は含みません。

| 表示例 | 意味 |
|---|---|
| `Est. USD 0.012000` | すべてのモデル呼び出しの推定額 |
| `Partial USD 0.009000 (3/4 calls)` | 4回中3回分の小計。試行全体の料金比較からは除外 |
| `USD N/A` | 算出に必要な使用量または単価が不足 |

### 復旧状態を確認する

```bash
uv run aws-rta scenario status alb-503
```

手動で投入した障害は自動リセットされません。復旧に失敗した場合やデモを中断する場合は、次のコマンドで正常状態に戻せます。

```bash
uv run aws-rta scenario reset alb-503 --allow-change
```

### 3モデルを各5回比較する

各試行の開始時、障害投入後、調査終了時（リセット前）に ALB の URL と実際の GET 結果を表示します。障害を手動投入し、観客に障害を説明してから AI の調査を開始します。最初の障害はあらかじめ `scenario inject` で投入しておいても構いません。

```bash
uv run aws-rta benchmark \
  --scenario alb-503 \
  --models ergo,sonnet,opus \
  --runs 5 \
  --seed 42 \
  --allow-change
```

1. 試行番号とモデル名を確認します。正常時は障害投入の質問に `y` と入力します。すでに ASG の切り離しと HTTP 503 が確認できた場合は、投入を省略します。
2. 画面に HTTP 503 と切り離し状態が表示されたら、ここで障害を説明します。待っている間はモデルを呼び出さず、復旧時間も計測しません。
3. 調査開始の質問に `y` と入力すると、障害を再確認して計測を始めます。試行後は自動でリセットし、次のモデルの投入確認で止まります。

どちらの質問でも Enter のみ、または `n` で中止します。開始前に中止すると、このコマンドで投入した障害はリセットし、事前に投入した障害はそのまま残します。

障害投入時に ASG を切り離してから15秒以上経っても HTTP 200 が続く場合は、検証用ターゲットグループに残った正常な ASG インスタンスの登録を解除します。この処理には `elasticloadbalancing:DeregisterTargets` が必要です。HTTP 503 を確認できない場合は計測を開始せず、リセットを試みます。

### 中断したベンチマークを再開する

同じ検証スタックで、元のコマンドに `--resume` を追加します。保存済みの試行は成功・失敗にかかわらずスキップします。試行順、モデル設定、実行上限などが一致しない場合は再開を中止します。別の出力先を使った場合は同じ `--output` を指定してください。

```bash
uv run aws-rta benchmark \
  --scenario alb-503 \
  --models ergo,sonnet,opus \
  --runs 5 \
  --seed 42 \
  --resume \
  --allow-change
```

### 結果を表示する

```bash
uv run aws-rta report --format table --input results/benchmark.json
uv run aws-rta report --format chart --input results/benchmark.json
```

比較は合計15試行です。結果を残す場合は実行ごとに `--output` のパスを変えます。同じ検証スタックは1台の端末から操作してください。使用したモデル設定、計測の解釈、取得不可の項目は [測定方法](docs/benchmark-methodology.md) を参照してください。実AWSでの503再現、各モデルの復旧、課金は実環境で確認する項目です。上記のコマンドで個別に確認できます。

障害投入と復旧判定のAWS統合テストは、検証スタックに対して明示的に実行できます。このテストはBedrockを呼び出しません。

```bash
ALLOW_INTEGRATION_CHANGE=1 uv run pytest tests/test_integration.py -m integration
```

## 費用と削除

インフラ費用には稼働中のALB、LCU、EC2、EBS、パブリックIPv4アドレス、転送量などが含まれます。構成・リージョン・稼働時間を [AWS Pricing Calculator](https://calculator.aws/) に入力して見積もり、実費は請求管理画面で確認します。ベンチマークに出る推論料金はトークン使用量から計算した推定額です。

ベンチマークや統合テストを終了し、デプロイ時と同じ `AWS_PROFILE` と `AWS_REGION` を設定します。リポジトリのルートから、構築方法に対応するコマンドを実行してください。CDK が確認を求めたら、削除対象を確認して `y` を入力します。

### ブラウザデモ用のベンチマーク3スタックをまとめて削除する

デプロイ時と同じ **`-c benchmark=true`** を指定します。`--all` は CDK アプリが今回生成するスタックすべてを対象にします。`-c benchmark=true` を省くと、通常の単一スタックが対象になります。

```bash
(cd infra && npx --yes aws-cdk@2.1151.0 destroy --all -c benchmark=true --profile "$AWS_PROFILE")
```

確認画面の削除対象が次の3つであることを確認してください。

- `AwsIncidentRtaErgo`
- `AwsIncidentRtaSonnet`
- `AwsIncidentRtaOpus`

### 通常の単一スタックを削除する

通常のデプロイで作成した `AwsIncidentRta` も削除する場合は、次のコマンドを別途実行します。`STACK_NAME` を変更していた場合はデプロイ時と同じ値を設定してください。

```bash
(cd infra && cdk destroy --profile "$AWS_PROFILE")
```

### 削除結果を確認する

CloudFormation コンソールで対象リージョンの「削除済み」スタックを表示し、削除した各スタックが `DELETE_COMPLETE` になったことを確認します。どちらの手順でも `CDKToolkit` とローカルの測定結果は残ります。

## 拡張

モデルはYAMLに別名と設定を追加します。シナリオは `SCENARIOS` に登録し、投入・問題文・独立判定・正常化を実装します。ツールを追加するときは許可対象、権限、変更監査を更新し、全モデルで同じツール定義を使用します。 [LT実演手順](docs/demo-guide.md)
