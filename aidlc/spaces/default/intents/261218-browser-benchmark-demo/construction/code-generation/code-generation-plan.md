## Summary

- Builds: ローカルの開始・進捗・再開・比較画面とモデル並列実行
- Touches: src/aws_rta/cli.py、web.py、web_benchmark.py、web_ui/、tests/test_web.py
- Tests: 要件ごとのオフラインテストと既存CLI回帰

## 実装手順

- [x] Step 1 — 既存pytestの設定を使ってテストランナーを確認し、オフラインベースラインを記録する（NFR3）。
- [x] Step 2 — `web_benchmark.py` にローカル保存とジョブ状態を実装する。ジョブはID、選択モデル・スタック・モデル設定・実行上限、試行回数、モデル別のAWS環境ID・結果・正常化保留フラグ・状態・エラーを保持する。成果物は原子的に保存し、ジョブ開始と再開を直列化する（FR4、NFR2）。
- [x] Step 3 — 保存・再読み込み、重複開始、保存済み試行と正常化の再開をpytestで確認する（FR4、NFR2）。
- [x] Step 4 — 既存の環境検証とスタック排他でモデルごとに異なる事前設定済みの対象を確認後、モデル別ワーカーで既存 `run_trial` の自動投入を使用する。未保存の試行だけを実行し、全モデルの正常化を確認した後で、既存の `summarize` による結果を返す（FR1、FR3、FR5、NFR3）。
- [x] Step 5 — 偽の検証環境と試行処理で並列性、重複割当拒否、追加承認を要求しない動作、失敗の集計と完了判定をテストする（FR1、FR3、FR5、NFR3）。
- [x] Step 6 — `aws-rta web --stack MODEL=STACK` と静的ファイル・状態・開始・再開を提供するループバックHTTPサーバーを実装する。既存CLIの入口を使い、新規依存を加えない。変更リクエストのオリジンとHostを検証し、ブラウザからのAWS対象指定を受け付けない（FR6、NFR1）。
- [x] Step 7 — HTTPの状態取得と開始・再開の入口、オリジンとHostの拒否、ループバック制約を実AWS変更なしでテストする（FR6、NFR1）。
- [x] Step 8 — 日本語の開始・モデル別進捗・再開・結果画面を実装する。結果列はモデル単位で並べ、完了をポーリングして結果へ遷移し、欠測を明示する。操作要素に `data-testid` を付与する（FR2、FR4、FR5）。
- [x] Step 9 — 画面の提供と比較データ契約をオフラインでテストし、可能な場合はローカルブラウザで完了・再開表示を確認する（FR2、FR4、FR5）。
- [x] Step 10 — 実演起動コマンドと各モデル用スタックの割当手順、前提、検証結果をこの作業のコード概要に残す（FR6）。

## Testing Contract

```json
{
  "version": 1,
  "methodology": "test-after",
  "source": "org",
  "ordering": "implement each applicable testable layer, then write and run that layer's tests.",
  "scope": "express",
  "test_strategy": "minimal",
  "project_type": "brownfield",
  "applicable_notes": [
    {
      "layer": "org",
      "text": "We treat tests as a first-class deliverable in every Bolt. The specific\nmethodology (TDD, BDD, ATDD, or classic test-after) is affirmed at\npractices-discovery and recorded in `team.md` under this heading with explicit\n`Methodology` and `Ordering` fields; Code Generation resolves those fields\nindependently from coverage, tooling, and scope notes.\n\nWhen no posture has been affirmed, our default per scope is:\n- **Methodology**: test-after\n- **Ordering**: implement each applicable testable layer, then write and run\n  that layer's tests.\n- `mvp`, `enterprise`, `feature`, `infra`, `classic` add an 80% line-coverage\n  floor and CI execution before merge.\n- `bugfix`, `security-patch` add a targeted regression for the specific\n  bug/vulnerability and require the existing suite to remain green.\n- `express` uses the Minimal strategy: requirement-driven unit tests (one per\n  requirement, with a happy-path floor per component); existing tests remain\n  green.\n- `poc`, `refactor`, `workshop` add no extra new-test floor and require the\n  existing suite to remain green.\n\nThe active `Test Strategy` still applies in every scope and determines test\nvolume/types. Scope floors are additive; they never reduce or replace the\nselected strategy.\n\nBuild and Test verifies defined coverage floors and affirmed quality targets;\nthey may not be weakened to make a step pass.\n\nAffirm a stricter posture in `team.md` if the team commits to one."
    }
  ],
  "obligations": {
    "strategy": "minimal",
    "strategy_volume": [
      "One verifiable test per requirement at the narrowest effective level.",
      "At least one happy-path unit test per component.",
      "Unit tests are the default; a bugfix/security scope floor may require an integration or E2E regression when that is the narrowest level that reproduces the defect."
    ],
    "scope_floor": [
      "Keep the existing test suite green.",
      "This scope adds no extra new-test floor beyond the selected test strategy."
    ],
    "combination_rule": "Apply every selected-strategy obligation and every scope-floor obligation; neither replaces the other, and a targeted scope regression may add the narrowest necessary test type beyond the strategy default."
  },
  "plan_profile": {
    "methodology": "test-after",
    "runner_step": "Verify the existing test runner/configuration and record the exact unit-scoped command.",
    "runner_ready_before_first_test": true,
    "testable_layers": [
      "Data model / database behavior",
      "Repository / data access",
      "Business logic",
      "API / endpoint",
      "Frontend behavior"
    ],
    "steps": [
      "Project structure and production configuration skeleton.",
      "Verify the existing test runner/configuration and record the exact unit-scoped command.",
      "Data model / database behavior - implement.",
      "Data model / database behavior - write and run its tests after implementation.",
      "Repository / data access - implement.",
      "Repository / data access - write and run its tests after implementation.",
      "Business logic - implement.",
      "Business logic - write and run its tests after implementation.",
      "API / endpoint - implement.",
      "API / endpoint - write and run its tests after implementation.",
      "Frontend behavior - implement.",
      "Frontend behavior - write and run its tests after implementation.",
      "Environment/build configuration.",
      "Documentation and traceability."
    ]
  },
  "input_sha256": "sha256:a6135fe2a4f63380a4f4185988712de9160223297840d34fd18047f0bcb34764",
  "contract_sha256": "sha256:a151e53721d296bcd64c2d073d96659c99bf8079f5108fe944fc8cc6847eb8d7"
}
```
