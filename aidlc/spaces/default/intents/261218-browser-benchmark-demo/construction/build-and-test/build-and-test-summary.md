# ビルドとテストのまとめ

wheel、静的チェック、オフラインの回帰テスト72件は成功。実演の前提は、モデルを2つ以上選べること、モデルごとに専用の検証スタックがあること、AWSとBedrockの実行権限があること。実ブラウザでのデモ操作と実AWSでの実測は未確認。

## Target Verification Matrix

| Target ID | Source | Expected | Actual | Evidence | Owning Stage | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| FR1 | 要件書 | 2モデル以上が並列実行し、環境の重複を拒否 | 同時実行と重複環境の拒否を確認 | `tests/test_web.py` | Build and Test | Met |
| FR2 | 要件書 | 進捗と比較指標がモデル別に横並びで表示される | HTTPの画面配信・比較データを確認。実ブラウザ表示は未確認 | [テスト結果](test-results.md) | Build and Test | Unverified |
| FR3 | 要件書 | 開始後に都度承認せず進む | 開始APIと自動試行を模擬環境で確認 | `tests/test_web.py` | Build and Test | Met |
| FR4 | 要件書 | 再起動後に未完了分から再開 | 保存・再読込・再試行・正常化を確認。実ブラウザの再開操作は未確認 | `tests/test_web.py` | Build and Test | Unverified |
| FR5 | 要件書 | 完了時に結果を表示し失敗も集計する | 完了状態と集計を確認。実ブラウザの自動表示は未確認 | [テスト結果](test-results.md) | Build and Test | Unverified |
| FR6 | 要件書 | ローカル端末から起動と操作ができる | CLI入口とループバックHTTPの開始・再開・状態取得を確認。実ブラウザ操作は未確認 | [テスト結果](test-results.md) | Build and Test | Unverified |
| NFR1 | 要件書 | ループバック、同一オリジン、対象の固定 | バインド先、外部Originと偽のHostの拒否、入力制約を確認 | `tests/test_web.py` | Build and Test | Met |
| NFR2 | 要件書 | 保存と再開が整合する | 競合排他、保存済み試行の維持、環境差異の拒否を確認 | `tests/test_web.py` | Build and Test | Met |
| NFR3 | 要件書 | 既存計測を再利用しCLIオフラインテストが通る | 失敗を含む比較を検証し、既存60件を含む72件が成功 | [テスト結果](test-results.md) | Build and Test | Met |

ブラウザ依存の行は実ブラウザでの確認が残る。実AWSのベンチマークには専用スタックと権限が必要で、本ステップのオフライン回帰には含めていない。
