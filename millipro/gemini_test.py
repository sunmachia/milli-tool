import os
import sys

from dotenv import load_dotenv
from google import genai
from google.genai import types

# ==========================================
# 1. APIキーの読み込み（.env から取得。コードには書かない）
# ==========================================
load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

def extract_songs():
    if not GEMINI_API_KEY:
        sys.exit("GEMINI_API_KEY が設定されていません。.env を確認してください。")

    # 2. 新しいGeminiの準備
    client = genai.Client(api_key=GEMINI_API_KEY)

    # 3. テスト用のダミーテキスト（実際のYouTubeコメントを想定）
    # わざと半角カタカナ（ﾌｫﾆｲ）や、表記がバラバラな状態にしています。
    sample_text = """
    今日の歌枠セトリ！
    1. ﾌｫﾆｲ (ツミキ)
    2. アイドル
    3. 少女レイ / みきとP
    最高だった〜！
    """

    # 4. AIへのお願い（プロンプト）
    prompt = f"""
    以下のテキストから、歌われた楽曲名とオリジナルアーティスト名を抽出して、JSON形式のリストで出力してください。
    キーは "song_title" と "original_artist" とし、アーティスト名が書かれていない場合は "不明" としてください。

    テキスト:
    {sample_text}
    """

    try:
        print("Geminiに分析をお願いしています（数秒かかります）...")
        
        # JSON形式で確実に出力させる設定（最新の書き方）
        response = client.models.generate_content(
            model='gemini-3.5-flash-lite', # 現在の最新・高速モデルを指定
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
            )
        )
        print("\n【Geminiの抽出結果（JSONデータ）】")
        print(response.text)
        
    except Exception as e:
        print(f"エラーが発生しました: {e}")

if __name__ == "__main__":
    extract_songs()