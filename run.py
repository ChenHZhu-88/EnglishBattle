"""啟動伺服器：python run.py"""
import os

from app import create_app, socketio

app = create_app()

if __name__ == "__main__":
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "5050"))
    # 本機預設開 debug；在 Render（會自動設定 RENDER 環境變數）預設關閉，避免 reloader 吃 CPU、debugger 外洩
    debug = os.environ.get("FLASK_DEBUG", "0" if os.environ.get("RENDER") else "1") == "1"
    print(f"\n  嗆爆英文 Battle English 啟動中 → http://127.0.0.1:{port}\n")
    socketio.run(app, host=host, port=port, debug=debug, use_reloader=debug,
                 allow_unsafe_werkzeug=True)
