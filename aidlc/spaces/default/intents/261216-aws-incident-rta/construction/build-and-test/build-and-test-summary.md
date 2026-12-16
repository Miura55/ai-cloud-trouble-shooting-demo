# ビルド・テスト概要

ローカルビルドと検証は成功。Python 3.12.10でwheelを生成し、CDK CLIでCloudFormationテンプレートを生成した。テストはCDKアサーションとオフライン試験を計17件実行した。数値のカバレッジ下限は設定されていない。

実AWS統合テストは明示実行の範囲。実際のALB 503、復旧、各モデルの応答・課金は未確認のため、デモの実測確認にはREADMEの手動実行が必要。

## Target Verification Matrix

| Target ID | Source | Expected | Actual | Evidence | Owning Stage | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| BUILD | FR1、NFR3 | wheelとCDKテンプレートを生成 | 両方成功 | test-results.md | Build and Test | Met |
| OFFLINE | FR1〜FR9、NFR1〜NFR3、Testing Contract | ローカルのテストが成功し、実AWS統合試験を分離する | 17成功、実AWS1件除外 | test-results.md | Build and Test | Met |
| STATIC | NFR3 | Ruffと型チェックの終了コード0 | 両方0 | test-results.md | Build and Test | Met |
| TRACE | 要件一覧 | 対応先のない要件0件 | 12件中0件 | cross-unit-traceability.md | Build and Test | Met |
