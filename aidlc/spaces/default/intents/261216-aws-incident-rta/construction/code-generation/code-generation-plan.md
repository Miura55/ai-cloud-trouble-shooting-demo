## Summary

- Builds: AWS障害対応RTAの検証基盤、モデル比較、LT用レポート
- Touches: pyproject.toml、config、infra、src/aws_rta、tests、README.md、docs
- Tests: 12件以上の要件別オフラインテストとCDK synth

## 実装手順

- [x] Step 1 Phase 1のPython構成。pyproject.toml、uv.lock、環境設定例、pytest・Ruff・型チェックを準備する。NFR3
- [x] Step 2 CDKでVPC、ALB、ターゲットグループ、EC2 ASG、識別タグ、Outputsを実装する。公開ALBへの疎通とEC2受信の限定、手動デプロイ・削除を考慮する。FR1
- [x] Step 3 シナリオ制御、独立した復旧判定、正常化を実装する。STSとスタック出力で対象を照合し、503の確認後に試行を許可する。FR2、NFR1
- [x] Step 4 Phase 1のCDKアサーション、シナリオ・VerifierのStubberテストを作成・実行し、CDK synthを確認する。FR1、FR2、NFR3
- [x] Step 5 Phase 2で公式資料に基づきモデル設定、Strandsによる共通プロンプト、調査・復旧ツール、単体実行を実装する。指定リソースだけを修復対象として検証し、独立した権限と実行経路を使用する。FR3、FR4、FR5、NFR1
- [x] Step 6 設定読み込み、生成されるエージェントの共通条件、許可範囲内外のAWS操作、単体実行をオフラインでテストする。FR3、FR4、FR5、NFR1
- [x] Step 7 Phase 3で直列比較、再現性のある順序、呼び出し・時間予算、安全な停止・リセット、計測、費用計算、JSON・CSVを実装する。FR5、FR6、FR7、NFR2
- [x] Step 8 反復・タイムアウト・復旧失敗・使用量欠損・費用・エクスポートをオフラインでテストする。FR5、FR6、FR7、NFR2
- [x] Step 9 Phase 4でRichの進捗、集計表、実測由来のPNG・SVG、CLI、README、LT用ドキュメントを完成させる。FR5、FR7、FR8、FR9
- [x] Step 10 CLI、集計、描画、手順の検証を行う。pytest、Ruff、型チェック、CDK synthを実行し、未検証の実AWS項目を明記する。FR5、FR7、FR8、FR9、NFR3

## Testing Contract

```json
{
  "version": 1,
  "methodology": "test-after",
  "source": "org",
  "ordering": "implement each applicable testable layer, then write and run that layer's tests.",
  "scope": "express",
  "test_strategy": "minimal",
  "project_type": "greenfield",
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
    "runner_step": "Bootstrap the minimal test runner/configuration and record the exact unit-scoped command.",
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
      "Bootstrap the minimal test runner/configuration and record the exact unit-scoped command.",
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
  "input_sha256": "sha256:6cb23162168334768ff8f29699669845616670119c9eb58bf9bb05af6fefd3de",
  "contract_sha256": "sha256:283a836cf0757ed2efa4b5dd3135f3986eb59880b3017f4ba87a685cfebedfdb"
}
```
