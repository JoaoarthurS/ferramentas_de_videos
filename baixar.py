import yt_dlp
import os
import tkinter as tk
from tkinter import messagebox, ttk
import threading

def baixar_video_thread(url, output_folder, status_label, download_button):
    """
    Função que roda em uma thread separada para não travar a interface.
    """
    try:
        if not os.path.exists(output_folder):
            os.makedirs(output_folder)

        ydl_opts = {
            'outtmpl': os.path.join(output_folder, '%(title)s.%(ext)s'),
            'format': 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best',
        }
        
        # Atualiza status na thread principal
        status_label.config(text="Baixando... Por favor aguarde.")
        
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])
            
        status_label.config(text="Download concluído com sucesso!")
        messagebox.showinfo("Sucesso", "Download concluído com sucesso!")
        
    except Exception as e:
        status_label.config(text="Erro ao baixar.")
        messagebox.showerror("Erro", f"Ocorreu um erro: {str(e)}")
    finally:
        # Reabilita o botão
        download_button.config(state=tk.NORMAL)

def iniciar_download():
    url = url_entry.get().strip()
    if not url:
        messagebox.showwarning("Aviso", "Por favor, insira um link.")
        return

    # Desabilita botão para evitar múltiplos cliques
    download_button.config(state=tk.DISABLED)
    status_label.config(text="Iniciando...")
    
    # Cria e inicia a thread de download
    thread = threading.Thread(target=baixar_video_thread, args=(url, "videos", status_label, download_button))
    thread.daemon = True # Fecha a thread se o programa fechar
    thread.start()

# Configuração da Janela Principal
root = tk.Tk()
root.title("Baixador de YouTube Shorts")
root.geometry("500x250")

# Estilo
style = ttk.Style()
style.configure("TButton", font=("Helvetica", 10))
style.configure("TLabel", font=("Helvetica", 10))

# Container principal
frame = ttk.Frame(root, padding="20")
frame.pack(fill=tk.BOTH, expand=True)

# Título
lbl_titulo = ttk.Label(frame, text="Baixar Vídeo do YouTube", font=("Helvetica", 14, "bold"))
lbl_titulo.pack(pady=(0, 15))

# Instrução
lbl_instrucao = ttk.Label(frame, text="Cole o link do vídeo abaixo:")
lbl_instrucao.pack(anchor=tk.W, pady=(0, 5))

# Campo de entrada
url_entry = ttk.Entry(frame, width=60)
url_entry.pack(pady=(0, 15), fill=tk.X)

# Botão
download_button = ttk.Button(frame, text="Baixar Agora", command=iniciar_download)
download_button.pack(pady=(0, 10), ipadx=10, ipady=5)

# Status
status_label = ttk.Label(frame, text="Pronto para baixar", foreground="gray")
status_label.pack(pady=(5, 0))

if __name__ == "__main__":
    root.mainloop()

