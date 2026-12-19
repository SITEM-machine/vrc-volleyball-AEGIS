"""AEGIS 録画係（ADR 0228・0242）。録画サーバーの PC で動き、頼まれた試合を人の手なしで撮る。

利用者の AEGIS とは別の配布物（AEGIS-Recorder-Setup）に入り、版も別に数える（__version__）。
中継とのやり取りの共通の部分と、録画の受け取りは aegis.remote にある。

- app          : 設定画面（合言葉・Google のサインイン・この PC の確認・自動起動・更新）
- service      : 録画係を動かし続ける入口（serve）
- autostart    : Windows のログイン時に録画係を自動で動かす（見張り役）
- agent        : 中継から指示を受けて撮影を進め、録画を上げる
- relay_client : 録画係から中継へ
- drive        : 録画を Google Drive へ上げる・サインイン
- recorder     : 仕事 1 件（招待を待つ → 入室 → カメラ → 撮影の準備 → 録画 → 片付け）
- vrc_log      : VRChat の output_log を読む（招待・入室・カメラの出来事）
- vrc_launch   : VRChat を探す・起動する・終了する・入室を待つ
- vrc_input    : VRChat の窓への入力とスクリーンショット（Windows 専用）
- vrc_status   : 録画アカウントのステータスの色を変える
- camera_open  : VRChat のカメラを画面の操作で開き、録画できる形にする
"""

# 録画係の版。利用者の AEGIS（aegis.__version__）とは別に数える。上げると release-recorder が配布物を作る
__version__ = "1.1.0"
