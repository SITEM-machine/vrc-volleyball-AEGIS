# 撮影は OBS の WebSocket と VRChat の OSC でアプリから一括操作する

ホームの「撮影」画面から、撮影の準備・録画の開始と停止・撮影の終わりを、それぞれボタン 1 つで行う。

- **まとめて準備する**: OBS が閉じていれば、OBS 同梱の obs-websocket を有効にして（`%APPDATA%\obs-studio\plugin_config\obs-websocket\config.json`）、AEGIS のプロファイルとシーンコレクションで開く。開いていて別のプロファイルなら、WebSocket で AEGIS のものに切り替える。VRChat には OSC（127.0.0.1:9000）で `/dolly/Play false` → `/usercamera/Mode 2`（ストリーム）→ `/usercamera/Streaming true`（Spout）→ `/dolly/Import <同梱 json の中身>` → `/dolly/Play true` を送る。VRChat はモードを変えた直後の指示を落とすことがあるので、間を空ける。
- **録画開始・録画停止**: 録画開始は、先に VRChat のドリーを頭から再生し（`/dolly/Play false` → `/dolly/Play true`、返事の `/dolly/Play true` を待つ）、Spout の映像が届くまで 1 秒置いてから obs-websocket の `StartRecord` を送る。ドリーのアニメーションは再生しないと 2 視点が動かないので、録画のたびに再生する。録画停止は `StopRecord`。停止で返る保存先から、そのまま取り込みへ進める。何度でも繰り返せる。
- **撮影を終える**: 録画中なら止め、`/dolly/Play false`・`/usercamera/Streaming false`・`/usercamera/Close` を送る。カメラが閉じたかは VRChat が 9001 に返す `/usercamera/Mode 0` で確かめ、返らなければ Close を値の形を変えて（true・1・値なし）送り直し、最後に `/usercamera/Mode 0` も送る。それでも返事が無ければ「閉じました」とは出さず、VRChat で手で閉じるよう知らせる（カメラのメニューを閉じていると、VRChat はカメラへの OSC を受け付けない）。そのあと OBS を強制ではない終了（WM_CLOSE）で閉じる。

WebSocket はパスワードを掛けて有効にする（サーバーは PC の外からも届くため）。その人が決めたポートとパスワードがあればそのまま使う。OBS が開いていて WebSocket が使えないときは、閉じて開き直すかを人に聞く（WebSocket の設定は OBS が閉じているときしか書けない）。WebSocket は標準ライブラリだけで話し、依存を増やさない。

初めて WebSocket を開いた OBS には、Windows が「ネットワークへのアクセスを許可しますか」と聞くことがあり、答えるまでアプリからつながらないことがある。そこで、初めて WebSocket を有効にしたときは最大 120 秒待ち、それでもつながらなければ「許可」を押すよう案内して、もう一度押せば OBS を開き直さずに続きから進める。OBS が開いているのにつながらないときも、すぐ開き直しを聞かず、20 秒待ってから、許可の確認と開き直しの両方を案内する。

OSC は届いたかの返事が無いので、VRChat が 9001 へ返す `/dolly/Play true` を聞いて、ドリーが動いたかを確かめる。9001 を他の OSC アプリが使っていれば聞けないので、確かめずに進んだことを画面に出す。

## VRChat の OSC でできないこと

VRChat の公開している OSC（2025.3.3 の `/usercamera/*`、カメラドリーの `/dolly/Play`・`PlayDelayed`・`Export`・`Import`）には、次の操作が無い。人が VRChat の中で行う。

- カメラを開く（`/usercamera/Mode` はカメラが開いているときだけ効く）。撮影のたびに手で開く。
- OSC 自体を有効にする。最初の 1 回だけ。
- カメラドリーの「ストリーミング」を「複数」にする、アンカーを「ワールド」にする。最初の 1 回だけ。

## Considered Options

- OBS の起動引数 `--startrecording` で録画を始める。止める手段が無く、繰り返せないので採らない。
- obs-websocket のパスワードを起動引数（`--websocket_password`）で渡す。サーバーの有効化は引数ではできず、設定ファイルを書く必要は変わらないので、設定ファイルだけにする。
- OBS を taskkill /F で終える。設定の書き戻しが行われず、次の起動でセーフモードの確認が出るので採らない。
