import os
import sys

from dotenv import load_dotenv
from googleapiclient.discovery import build

# ==========================================
# 1. APIキーの読み込み（.env から取得。コードには書かない）
# ==========================================
load_dotenv()

YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY")

# ==========================================
# 2. テスト対象のチャンネルID
# （例として、甘狼このみさんのチャンネルIDを入れています）
# ==========================================
CHANNEL_ID = "UCbntVBSebvO5zT3cQYIxbWQ"

def get_latest_videos():
    if not YOUTUBE_API_KEY:
        sys.exit("YOUTUBE_API_KEY が設定されていません。.env を確認してください。")

    # YouTube APIの準備
    youtube = build('youtube', 'v3', developerKey=YOUTUBE_API_KEY)

    try:
        # ① チャンネル情報から「アップロード済みプレイリスト(uploads)」のIDを取得
        print("チャンネル情報を取得中...")
        channel_request = youtube.channels().list(
            part="contentDetails",
            id=CHANNEL_ID
        )
        channel_response = channel_request.execute()

        # アップロード済みプレイリストのIDを抽出
        uploads_playlist_id = channel_response['items'][0]['contentDetails']['relatedPlaylists']['uploads']
        
        # ② プレイリストの中から最新の動画を5件取得
        print("最新の動画リストを取得中...\n")
        playlist_request = youtube.playlistItems().list(
            part="snippet",
            playlistId=uploads_playlist_id,
            maxResults=5 # ← ここで取得する件数を決めています
        )
        playlist_response = playlist_request.execute()

        # ③ 結果を分かりやすく表示
        print("【甘狼このみさんの最新動画 5件】")
        for item in playlist_response['items']:
            title = item['snippet']['title']
            video_id = item['snippet']['resourceId']['videoId']
            print(f"・{title}")
            print(f"  URL: https://youtu.be/{video_id}\n")

    except Exception as e:
        print(f"エラーが発生しました: {e}")

if __name__ == "__main__":
    get_latest_videos()