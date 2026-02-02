import yt_dlp
import sys

def get_channel_videos(channel_url):
    ydl_opts = {
        'extract_flat': True,  # Don't download, just extract metadata
        'quiet': True,         # Less output
        'ignoreerrors': True,  # Skip errors
    }

    print(f"Buscando vídeos do canal: {channel_url}...")
    
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        try:
            result = ydl.extract_info(channel_url, download=False)
            
            if 'entries' in result:
                videos = result['entries']
                print(f"Encontrados {len(videos)} vídeos.")
                
                links = []
                for video in videos:
                    # 'url' might be just the video ID depending on extract_flat, 
                    # but usually yt-dlp provides a 'url' field or we can construct it.
                    video_url = video.get('url')
                    title = video.get('title', 'Sem título')
                    
                    if video_url:
                        # Sometimes extracting from channel results in just the ID in 'id' or relative url
                        # Let's ensure we have a full link
                        if not video_url.startswith('http'):
                            video_url = f"https://www.youtube.com/watch?v={video.get('id')}"
                        
                        links.append((title, video_url))
                        # print(f"{title}: {video_url}")
                
                return links
            else:
                print("Nenhum vídeo encontrado ou estrutura inesperada.")
                return []
                
        except Exception as e:
            print(f"Erro ao extrair informações: {e}")
            return []

if __name__ == "__main__":
    if len(sys.argv) > 1:
        channel_url = sys.argv[1]
    else:
        channel_url = input("Digite a URL do canal (ex: https://www.youtube.com/@Canal/shorts): ")

    # Ajusta URL para garantir que pegue os shorts
    channel_url = channel_url.strip()
    if not channel_url.endswith('/shorts'):
        if channel_url.endswith('/videos'):
             channel_url = channel_url.replace('/videos', '/shorts')
        elif channel_url.endswith('/featured'):
             channel_url = channel_url.replace('/featured', '/shorts')
        elif '/@' in channel_url and '/shorts' not in channel_url: 
             # Se for URL raiz do canal (ex: youtube.com/@Canal), adiciona /shorts
             if channel_url.endswith('/'):
                 channel_url += 'shorts'
             else:
                 channel_url += '/shorts'
        print(f"URL ajustada para buscar shorts: {channel_url}")

    videos = get_channel_videos(channel_url)
    
    if videos:
        with open("lista_shorts.txt", "w", encoding="utf-8") as f:
            for title, url in videos:
                # Shorts costumam ter URL específica, mas watch?v= funciona.
                # Se desejar o link no formato shorts:
                # url = url.replace("watch?v=", "shorts/") 
                line = f"{url} | {title}"
                print(line)
                f.write(line + "\n")
        print(f"\nLista de links salva em 'lista_shorts.txt'")
