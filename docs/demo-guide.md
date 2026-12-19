# 5〜10分のLT実演

1. **1分** — 検証環境の構成を示し、仮説を「復旧時間・成功率・推論費がどう変わるか」として紹介します。

   [![検証環境の AWS 構成図。青い実線は HTTP 通信、赤い破線は ASG とターゲットグループの紐付け](aws-architecture.png)](aws-architecture.png)

   青い実線に沿って利用者から EC2 までの通信経路を示し、赤い破線を指して「この紐付けを外すと、EC2 は動いたままでも ALB の転送先がなくなります」と説明します。

2. **1分** — `aws-rta scenario status alb-503` で初期状態を表示し、ターゲットの登録状態とHTTPを照合する判定を説明します。続いて次のコマンドで障害を投入し、再度状態を表示します。

   ```bash
   uv run aws-rta scenario inject alb-503 --allow-change
   ```

   ```bash
   uv run aws-rta scenario status alb-503
   ```

3. **2〜4分** — `uv run aws-rta run --scenario alb-503 --model ergo --allow-change --output results/live.json` を実行し、ツールイベントと結果を見せます。再度 `scenario status alb-503` で5項目がすべて `true` に戻ったか確認します。失敗時は `uv run aws-rta scenario reset alb-503 --allow-change` で手動復旧します。
4. **1〜3分** — 事前に同条件で取得した比較結果の集計表とグラフを示します。503からの復旧時間と、LLM推論時間は別々に読みます。

当日前に検証用アカウントを準備し、各モデルの利用権限、正常状態、比較結果の保存を確認してください。会場回線やAWSでライブ試行が止まった場合は、事前に実測したJSONでレポートを実行するか、保存済みPNG・SVGを提示します。事前実測がない場合は構成図とオフラインテストを使って判定の仕組みを示し、実測値は提示しません。

終了後に検証環境の正常状態を確認し、不要になったスタックを [README の削除手順](../README.md#費用と削除) に沿って削除します。
