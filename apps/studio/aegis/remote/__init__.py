"""録画サーバー（ADR 0228）。録画を、録画専用の VRChat アカウントを動かす別の PC に頼む。

利用者の AEGIS の側:
- relay       : 中継（services/recorder-relay）とのやり取り。利用者の側と録画係の側
- session     : 録画サーバーに頼む撮影（capture.Session と同じ形）

録画サーバーの側（録画係。頼まれた試合を人の手なしで撮る）:
- agent       : 動き続けて、中継から指示を受けて撮影を進め、録画を上げる
- recorder    : 仕事 1 件（招待を待つ → 入室 → カメラ → 撮影の準備 → 録画 → 片付け）
- vrc_log     : VRChat の output_log を読む（招待・入室・カメラの出来事）
- vrc_launch  : VRChat を探す・起動する・終了する・入室を待つ
- vrc_input   : VRChat の窓への入力とスクリーンショット（Windows 専用）
- camera_open : VRChat のカメラを画面の操作で開き、録画できる形にする

手で試すときは `python -m aegis.remote`。画面（Qt）には依存しない。
"""
