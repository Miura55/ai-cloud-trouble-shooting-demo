# Amazon Ergo vs Claude — AWS障害対応RTA

同じALB 503障害をAmazon Ergo、Claude Sonnet、Claude Haikuに提示し、復旧時間、成功率、推論料金を比較するLT向けベンチマークです。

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
export AWS_ACCOUNT_ID='<検証アカウントの12桁ID>'
export AWS_REGION='ap-northeast-1'
```

### 2. CloudFormation テンプレートを確認する

リポジトリのルートから `infra` に移動します。以降の CDK コマンドはこのディレクトリで実行します。

```bash
cd infra
cdk synth --profile "$AWS_PROFILE"
```

### 3. 初回のみ CDK のデプロイ環境を準備する

対象のアカウントとリージョンで `cdk bootstrap` を実行済みなら、手順4に進んでください。

```bash
cdk bootstrap "aws://${AWS_ACCOUNT_ID}/${AWS_REGION}" \
  --profile "$AWS_PROFILE"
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

## 障害シナリオと比較

まず正常状態を確認します。投入とリセットは単独でも確認できます。比較は各試行で障害投入から正常化まで実行するため、単独投入した場合は先にリセットしてください。

```bash
uv run aws-rta scenario status alb-503
```

### 手動で障害を投入してリセットする（任意）

```bash
uv run aws-rta scenario inject alb-503 --allow-change
uv run aws-rta scenario status alb-503
uv run aws-rta scenario reset alb-503 --allow-change
```

### 1モデルで復旧を試す

```bash
uv run aws-rta run \
  --scenario alb-503 \
  --model ergo \
  --allow-change
```

### 3モデルを各5回比較する

```bash
uv run aws-rta benchmark \
  --scenario alb-503 \
  --models ergo,sonnet,haiku \
  --runs 5 \
  --seed 42 \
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

```bash
cd infra
cdk destroy --profile "$AWS_PROFILE"
cd ..
```

## 拡張

モデルはYAMLに別名と設定を追加します。シナリオは `SCENARIOS` に登録し、投入・問題文・独立判定・正常化を実装します。ツールを追加するときは許可対象、権限、変更監査を更新し、全モデルで同じツール定義を使用します。 [LT実演手順](docs/demo-guide.md)
