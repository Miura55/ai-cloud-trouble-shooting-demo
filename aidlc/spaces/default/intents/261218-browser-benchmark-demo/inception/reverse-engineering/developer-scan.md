## Developer Code Scan Results

### Scan Coverage

- **Analyzed deeply**: `./`（手書きのアプリケーション、CLI、検証基盤、テスト、設定、運用文書）
  - `src/aws_rta/`
  - `infra/`
  - `tests/`
  - `config/`
  - `docs/`
  - `README.md`、`pyproject.toml`、`.env.example`、ルートのバージョン管理設定
- **Skimmed only**: なし。生成されたロックファイルは依存バージョンの確認に使用。
- **Left out**: ローカル資格情報と設定、生成済み結果とビルド出力、依存ディレクトリとキャッシュ、ワークフロー管理領域とその統合設定。

### Packages Found

- `aws_rta`（Python パッケージ） — AWS 障害復旧の計測、CLI、結果集計。
- `infra`（Python CDK アプリケーション） — ALB、ターゲットグループ、ASG、EC2 で構成する専用検証スタック。

### Build System

- **Type**: Python 3.12 以上、uv、Hatchling でランタイムをパッケージ化。CDK は別途手動実行。
- **Config Files**: `pyproject.toml`、`uv.lock`、`infra/cdk.json`、`infra/cdk.context.json`。
- **Build Dependencies**: wheel は `src/aws_rta` を含む。IaC は開発依存の AWS CDK と constructs を利用。実行時に CloudFormation 出力を参照。

### APIs Discovered

- ローカル操作は Typer CLI の `models`、`infra`、`scenario`、`run`、`benchmark`、`report`。
- ALB の正常性照合に `GET /` を利用。ブラウザ GUI を提供するアプリケーション HTTP サーバーは未実装。
- 統合点は `benchmark.run_trial` のイベント／保存コールバック、シナリオの5メソッド、`config.load_models`、`reports.summarize`。

### Frameworks & Libraries

- ロック上の主なバージョンは boto3 / botocore 1.45.1、Strands Agents 1.70.0、Pydantic 2.14.4、Typer 0.29.3、AWS CDK 2.279.0、pytest 9.2.0。全直接依存の用途は成果物の `technology-stack.md` を参照。

### Test Coverage

- **Test Directories**: `tests/` のオフライン、CDK 構成、オプトイン AWS 統合テスト。
- **Test Frameworks**: pytest、Typer CliRunner、CDK assertions、モック／スタブ。
- **Coverage Config**: 計測設定なし。テストは静的確認のみ。

### Code Quality Indicators

- **Linting**: `pyproject.toml` に Ruff と mypy の設定。README にローカル実行手順。
- **CI/CD**: アプリケーション固有のパイプライン未確認。README に手動 CDK 手順。
- **Documentation**: README と `docs/` に実演、計測、構成と権限を記載。

### Technical Debt Signals

- 条件検証、入力待ち、計測ループ、進捗表示、再開判断が `cli.execute` 周辺に集中。
- 連続した試行の保存行のみで再開を判定。未完了試行の状態およびクラウド側のリセット完了は保存されない。

## Handoff Summary

- **Intent-relevant finding**: `src/aws_rta/cli.py:182` と `src/aws_rta/cli.py:245` では、同一スタックを排他したうえで各モデルを順番に実行し、障害投入と調査開始に CLI 確認を挟む。`src/aws_rta/benchmark.py` の試行処理と `src/aws_rta/reports.py` の集計には端末描画への依存がなく、別の入口から利用できる。
- **Risks / follow-up**: 同じスタックで複数試行を重ねると、共通の障害状態と検証値を試行ごとに分離できない。並行実行の環境分離、未完了試行の再開条件、CLI との互換性を設計時に確認する。
