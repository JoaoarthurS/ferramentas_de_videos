import yt_dlp
import os

def baixar_videos_da_lista(arquivo_lista, output_folder):
    if not os.path.exists(output_folder):
        os.makedirs(output_folder)

    # Configurações do yt-dlp copiadas e adaptadas de baixar.py
    ydl_opts = {
        'outtmpl': os.path.join(output_folder, '%(title)s.%(ext)s'),
        'format': 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best',
        'ignoreerrors': True,  # Ignora erros e continua para o próximo vídeo
        'quiet': False, # Mostra progresso no terminal
    }

    try:
        with open(arquivo_lista, 'r', encoding='utf-8') as f:
            linhas = f.readlines()
    except FileNotFoundError:
        print(f"O arquivo {arquivo_lista} não foi encontrado.")
        return

    urls_para_baixar = []
    
    # Processa o arquivo para extrair as URLs
    for linha in linhas:
        if not linha.strip():
            continue
        
        # O formato é "URL | Título", pegamos a parte antes do pipe
        partes = linha.split(' | ')
        if len(partes) > 0:
            url = partes[0].strip()
            if url:
                urls_para_baixar.append(url)

    print(f"Encontrados {len(urls_para_baixar)} vídeos para baixar.")

    # Inicia o download
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        for i, url in enumerate(urls_para_baixar, 1):
            print(f"[{i}/{len(urls_para_baixar)}] Baixando: {url}")
            try:
                ydl.download([url])
            except Exception as e:
                print(f"Erro ao baixar {url}: {str(e)}")

if __name__ == "__main__":
    # Caminhos relativos ao local script
    arquivo_lista = 'lista_shorts.txt'
    pasta_videos = 'videos'
    
    baixar_videos_da_lista(arquivo_lista, pasta_videos)
