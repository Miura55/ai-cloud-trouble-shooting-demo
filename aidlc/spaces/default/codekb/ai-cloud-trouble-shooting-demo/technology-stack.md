# 技術スタック

`pyproject.toml` の本体は Python 3.12 以上。ローカル開発は uv、ビルドは Hatchling（ビルド依存としてバージョン指定なし）。CDK CLI には Node.js を使う。

| 用途 | ライブラリとロック済みバージョン |
| --- | --- |
| 推論と AWS API | strands-agents 1.70.0、boto3 / botocore 1.45.1 |
| CLI と端末表示 | Typer 0.29.3、Rich 15.0.0 |
| 設定 | Pydantic 2.14.4、PyYAML 6.0.5 |
| グラフ | Matplotlib 3.11.2 |
| IaC | aws-cdk-lib 2.279.0、constructs 10.8.1 |
| テストと静的解析 | pytest 9.2.0、Ruff 0.17.7、mypy 2.4.1、PyYAML の型スタブ |

バージョンは `uv.lock` の記録値。クラウド上のアプリは Amazon Linux 2023 の EC2 で Python 標準 HTTP サーバーを動かす。
