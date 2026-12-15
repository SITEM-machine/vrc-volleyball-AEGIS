"""録画サーバーに頼む（利用者の AEGIS の側、ADR 0228）。録画を、録画専用の VRChat アカウントを動かす別の PC に頼む。

- relay       : 中継（Firebase、services/recorder-firebase）とのやり取り。利用者の側と、録画係と共通の部分
- firebase    : Firebase の Authentication と Realtime Database を REST で使う部品
- session     : 録画サーバーに頼む撮影（capture.Session と同じ形）
- gdrive      : 上がった録画を Google Drive から受け取る

録画サーバーの側（録画係）は aegis.recorder にあり、別の配布物「AEGIS 録画係」に入る（ADR 0242）。
利用者の配布物には入れないので、ここから aegis.recorder を読み込まない（tests/test_recorder_split.py で確かめる）。
画面（Qt）には依存しない。
"""
