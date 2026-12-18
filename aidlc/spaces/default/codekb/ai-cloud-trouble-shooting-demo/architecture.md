# システム構成

## Architecture Analysis

### System Overview

ローカル Python CLI が試行を制御し、Bedrock 上のモデルが検証スタックを調査・復旧する。環境の状態、計測値とモデル別集計をそれぞれシナリオ、試行ランナー、レポートが担当する。

### Architectural Style

単一のローカルプロセスが AWS SDK で外部サービスを呼ぶ構成。AWS CDK でデプロイした専用スタックでは、インターネット向け ALB が分離サブネット内の ASG 配下の EC2 に転送する。

### Component Relationships

```mermaid
flowchart LR
    CLI[CLI] --> Runner[試行ランナー]
    CLI --> Report[レポート]
    Runner --> Agent[Strands]
    Agent --> Bedrock[Bedrock]
    Agent --> Sandbox[AWS 検証スタック]
    Runner --> Scenario[シナリオと独立判定]
    Scenario --> Sandbox
    Runner --> Results[ローカル結果]
    Results --> Report
```

テキスト版。CLI は試行ランナーとレポートを呼ぶ。ランナーは Strands に推論を依頼し、シナリオで検証スタックの状態を確認する。レポートはランナーが保存した結果を読む。

### Data Flow

YAML からモデル定義を読み、CloudFormation 出力を照合して環境を確定する。各試行はイベントを進捗表示に送り、独立判定と使用量を試行レコードにまとめる。CLI は試行順と上限を加えて JSON/CSV に保存する。

### Key Design Decisions

- 同一スタックの CLI 操作は、アカウント・リージョン・スタックから決めるローカルのループバックポートで排他する。複数ホスト間の排他は提供しない。
- 計測は障害確認後に開始し、モデルによる自己申告から独立した判定を使う。
- スタックタグ、STS のアカウント、ARN、ALB DNS を照合する。エージェントに渡す変更操作にも対象の照合がある。

### Improvement Opportunities

ブラウザ側で再利用できるランナー／集計と、CLI に結合した進行・確認を [品質・改修影響](code-quality-assessment.md) に整理した。

## Interaction Diagrams

```mermaid
sequenceDiagram
    participant CLI
    participant Scenario as シナリオ
    participant Runner as 試行ランナー
    participant Agent as Strands
    participant Store as 結果ファイル
    CLI->>Scenario: 障害投入または投入済み状態の確認
    CLI->>Runner: 調査開始を確認して試行実行
    Runner->>Scenario: 障害の再確認
    Runner->>Agent: 問題文で調査と復旧を開始
    loop 試行期限内
        Runner->>Scenario: 独立した復旧判定
    end
    Runner->>Scenario: 最終状態を確認
    Runner->>CLI: 保存コールバック
    CLI->>Store: 試行を保存
    CLI->>Scenario: 次の試行用に正常化
```

テキスト版。ベンチマークの CLI は障害を確認して計測を始める。試行中はエージェントの進捗と独立した復旧判定が並行する。保存後にシナリオを正常化し、次のモデルに進む。
