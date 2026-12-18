# コンポーネント一覧

## CLI
`cli.py` は Typer の操作入口、AWS セッションと環境の初期化、試行順と再開、確認、Rich の進捗表示を扱う。計測、環境、シナリオ、集計を呼び出す。

## 試行ランナー
`benchmark.py` はスタック単位のローカル排他、試行順、独立ポーリング、制限時間と結果の保存、推定費用を扱う。シナリオとエージェントに依存する。

## エージェント
`agents.py` は Strands の共通プロンプト、Bedrock ストリーミングの観測、予算、11 の観測ツールと2つの復旧ツールを提供する。Boto3 クライアントと検証対象のリソース情報を使う。

## 検証環境
`environment.py` は STS と CloudFormation から対象を取得し、ALB の実体と照合して HTTP 応答を取得する。

## 障害シナリオ
`scenarios.py` は `Scenario` と `Alb503` を定義する。検証環境と AWS クライアントを使って障害再現、独立判定、正常化を行う。

## モデル設定
`config.py` と `config/models.yaml` はモデル別名、推論設定、単価を読み込み、Pydantic で検証する。

## レポート
`reports.py` はモデル別集計、Rich の比較表、Matplotlib の画像を生成する。入力は保存済み試行と共通の辞書形式。

## CDK 検証基盤
`infra/app.py` と `infra/stacks/alb_stack.py` は VPC、ALB、TG、ASG、EC2 と正常応答用アプリを構成し、検証環境の識別情報を CloudFormation から出力する。
