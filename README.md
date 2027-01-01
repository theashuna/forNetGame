# 公開チャットとミニゲーム

## ローカルで試す

Python 3 が入ったPCで、このフォルダーから依存パッケージをインストールし、サーバーを起動します。

```powershell
python -m pip install -r requirements.txt
python server.py
```

チャットは `http://localhost:8000/chat.html`、将棋は `http://localhost:8000/shogi.html`、四人麻雀は `http://localhost:8000/mahjong.html` で開きます。同じWi-Fiの端末からは、起動時に表示されるIPアドレスを使ってアクセスします。

レトロゲームの一覧は `http://localhost:8000/index.html` から開けます。2D格闘ゲームは一覧の「ワールドファイターズ」または `http://localhost:8000/fight.html` から遊べます。

## インターネットに公開する

GitHub PagesはHTML/CSS/JavaScriptを配信する静的ホスティングのため、Pythonの `server.py` は動きません。Pythonを実行できるWeb Serviceに、このリポジトリ一式をデプロイしてください。

`requirements.txt` には将棋の合法手判定に使う `python-shogi` と、麻雀の役・点数・シャンテン判定に使う `mahjong` が含まれています。

Renderを使う場合の設定例:

- **New → Web Service** でGitHubリポジトリを接続
- **Build Command:** `pip install -r requirements.txt && python -m compileall -q server.py`
- Start Command: `python server.py`
- サービスは `PORT` 環境変数を自動的に読み取ります
- デプロイ後、発行されたHTTPS URLの `/chat.html` を開く

`requirements.txt` はリポジトリの一番上に置きます。

## 公開ルームについて

- メッセージは直近100件をメモリーに保持します。サーバー再起動・再デプロイで消去されます。
- この試作は匿名の単一公開ルームです。アクセスできる人は誰でも投稿・閲覧できます。個人情報や秘密は送らないでください。
- 対局ルームとチャット履歴はサーバーのメモリー上にあり、サーバー再起動・休止で消去されます。
- 麻雀は招待コードで4人が参加してから半荘を開始します。赤ドラ、喰いタン、喰い替え、飛び終了はルーム作成時に選択し、捨て牌の表示（コンパクト／卓囲み配置）は各端末で個別に選べます。表示設定はそのブラウザーに保存され、対局中も変更できます。打牌、リーチ、ツモ・ロン、チー・ポン・カンに対応しています。
- 複数インスタンスでの運用、ログイン、通報・モデレーション、永続保存には対応していません。
