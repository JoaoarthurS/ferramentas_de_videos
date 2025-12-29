#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
transcrever_videos.py — versão SOLID (modo simplificado sem extração manual com ffmpeg)

Objetivo:
- Ler vídeos em `videos/` (ou pasta informada)
- Transcrever diretamente cada arquivo de vídeo com OpenAI Whisper usando `model.transcribe(<arquivo.mp4>)`
- Salvar .txt em `roteiros/` (ou pasta informada)
- Progresso com tqdm e logs em arquivo

Diferença desta versão: NÃO fazemos mais a etapa manual de extrair WAV via ffmpeg-python; delegamos ao próprio Whisper
que internamente chamará o binário `ffmpeg` para decodificar. Você ainda precisa ter o ffmpeg instalado no sistema,
mas o código não gerencia mais a extração.

Princípios SOLID aplicados:
- SRP: cada classe tem uma responsabilidade (descoberta, localização ffmpeg, extração, transcrição, orquestração, logging).
- OCP: fácil adicionar novos localizadores, extratores, transcritores ou filtros de arquivos.
- LSP/ISP: protocolos (interfaces) pequenos permitem substituição de implementações.
- DIP: orquestrador depende de abstrações, não de implementações concretas.

Requisitos mínimos: Python 3.8+
"""

import argparse
import logging
import os
import shutil
import sys
import tempfile  # ainda usado apenas se futuramente reativarmos extração manual (mantido para fácil reversão)
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import List, Protocol, runtime_checkable, Optional

# Dependências (tentativas de import; tratamos erros mais abaixo)
# Nesta versão simplificada não precisamos importar ffmpeg-python; Whisper se encarrega de usar ffmpeg via subprocess.
ffmpeg = None  # Mantido somente para compatibilidade se for reintroduzido.
_ffmpeg_import_err_msg = ""

try:
    import whisper  # openai-whisper
except Exception:
    whisper = None

try:
    import torch
except Exception:
    torch = None

from tqdm import tqdm  # progress bar

# -------------------------
# Configuração de logging
# -------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)]
)

logger = logging.getLogger("transcrever_videos")

# -------------------------
# Abstrações (DIP) e utilitários
# -------------------------
VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".flv", ".wmv"}


@runtime_checkable
class VideoFinder(Protocol):
    def find(self, videos_dir: Path) -> List[Path]: ...


class DefaultVideoFinder:
    def find(self, videos_dir: Path) -> List[Path]:
        if not videos_dir.exists():
            return []
        files = [p for p in videos_dir.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS]
        files.sort()
        return files


@runtime_checkable
class FFmpegLocator(Protocol):
    def locate(self) -> Optional[str]: ...


class EnvAndPathFFmpegLocator:
    """Imita a lógica existente: FFMPEG_PATH, PATH e diretórios comuns (Windows)."""

    def locate(self) -> Optional[str]:
        # 1. Variável de ambiente explícita
        env_path = os.environ.get("FFMPEG_PATH")
        if env_path:
            p = Path(env_path)
            if p.is_file():
                return str(p)
            if p.is_dir():
                for candidate in [p / "ffmpeg.exe", p / "ffmpeg"]:
                    if candidate.is_file():
                        return str(candidate)

        # 2. PATH normal
        which_path = shutil.which("ffmpeg")
        if which_path:
            return which_path

        # 3. Locais comuns (principalmente Windows)
        possible_dirs = []
        home = Path.home()
        local_app = home / "AppData" / "Local"
        prog_files = Path(os.environ.get("ProgramFiles", "C:/Program Files"))
        prog_files_x86 = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"))

        possible_dirs.extend([
            Path("C:/ffmpeg/bin"),
            Path("C:/ffmpeg"),
            prog_files / "ffmpeg" / "bin",
            prog_files / "ffmpeg",
            prog_files_x86 / "ffmpeg" / "bin",
            prog_files_x86 / "ffmpeg",
            Path("C:/ProgramData/chocolatey/lib/ffmpeg/tools/ffmpeg/bin"),
            home / "scoop" / "apps" / "ffmpeg" / "current" / "bin",
            home / "Downloads" / "ffmpeg" / "bin",
            local_app / "ffmpeg" / "bin",
        ])

        for d in possible_dirs:
            for name in ("ffmpeg.exe", "ffmpeg"):
                candidate = d / name
                if candidate.is_file():
                    return str(candidate)

        return None


@runtime_checkable
class DummyAudioExtractor(Protocol):  # Mantido como Protocolo para compatibilidade com @runtime_checkable
    def extract(self, *args, **kwargs): ...  # pragma: no cover - não usado nesta versão


@runtime_checkable
class Transcriber(Protocol):
    def transcribe(self, audio_path: Path, language: str = "pt") -> str: ...


class WhisperTranscriber:
    def __init__(self, model) -> None:
        self._model = model

    def transcribe(self, audio_path: Path, language: str = "pt") -> str:
        try:
            result = self._model.transcribe(str(audio_path), language=language)
            return result.get("text", "").strip()
        except Exception as e:
            raise RuntimeError(f"Erro na transcrição com Whisper: {e}") from e


@runtime_checkable
class LogSink(Protocol):
    def append(self, text: str) -> None: ...
    def close(self) -> None: ...


class FileLogSink:
    def __init__(self, out_dir: Path) -> None:
        self._path = out_dir / "transcription_log.txt"
        self._f = None

    def open(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._f = open(self._path, "a", encoding="utf-8")
        self.append(f"\n=== Início: {datetime.now().isoformat()} ===\n")

    def append(self, text: str) -> None:
        if self._f is None:
            raise RuntimeError("LogSink não foi aberto")
        self._f.write(text)
        if not text.endswith("\n"):
            self._f.write("\n")
        self._f.flush()

    def close(self) -> None:
        if self._f is not None:
            self._f.write(f"=== Fim: {datetime.now().isoformat()} ===\n")
            self._f.close()
            self._f = None


@dataclass
class TranscriptionConfig:
    videos_dir: Path
    out_dir: Path
    model_name: str
    overwrite: bool


class TranscriptionPipeline:
    """Orquestrador: agora chama Whisper diretamente no arquivo de vídeo (sem WAV intermediário explícito)."""

    def __init__(
        self,
        finder: VideoFinder,
        ffmpeg_locator: FFmpegLocator,
        logger: logging.Logger,
    ) -> None:
        self._finder = finder
        self._ffmpeg_locator = ffmpeg_locator
        self._logger = logger

    def run(self, cfg: TranscriptionConfig) -> None:
        cfg.out_dir.mkdir(parents=True, exist_ok=True)
        log_sink = FileLogSink(cfg.out_dir)
        log_sink.open()
        try:
            ffmpeg_path = self._ffmpeg_locator.locate()
            if not ffmpeg_path:
                msg = (
                    "Binário 'ffmpeg' não encontrado.\n"
                    "Como resolver (Windows):\n"
                    "  1) Chocolatey: choco install ffmpeg  (reinicie o terminal)\n"
                    "  2) Winget: winget install --id=Gyan.FFmpeg  (ou outro pacote confiável)\n"
                    "  3) Manual: baixe build em https://www.gyan.dev/ffmpeg/builds/ ; extraia e adicione a 'bin' ao PATH\n"
                    "  4) Alternativa: defina variável de ambiente FFMPEG_PATH apontando para ffmpeg.exe\n"
                    "Verifique também se reabriu o PowerShell após alterações no PATH."
                )
                self._logger.error(msg)
                log_sink.append(msg)
                sys.exit(1)
            else:
                self._logger.info(f"ffmpeg detectado em: {ffmpeg_path}")
                log_sink.append(f"ffmpeg: {ffmpeg_path}")

            video_files = self._finder.find(cfg.videos_dir)
            if not video_files:
                msg = f"Nenhum arquivo de vídeo encontrado em {cfg.videos_dir.resolve()}."
                self._logger.info(msg)
                log_sink.append(msg)
                return

            # Seleciona dispositivo
            device = "cpu"
            if torch is not None and torch.cuda.is_available():
                device = "cuda"
            self._logger.info(f"Dispositivo de inferência definido como: {device}")
            log_sink.append(f"Dispositivo: {device}")

            # Carregar modelo Whisper
            if whisper is None:
                msg = ("Biblioteca 'openai-whisper' não instalada. Instale com pip install openai-whisper==20231117")
                self._logger.error(msg)
                log_sink.append(msg)
                sys.exit(1)

            try:
                self._logger.info(f"Carregando modelo Whisper '{cfg.model_name}' (isso pode demorar na primeira vez)...")
                model = whisper.load_model(cfg.model_name, device=device)
                self._logger.info("Modelo carregado com sucesso.")
                log_sink.append(f"Modelo '{cfg.model_name}' carregado.")
            except Exception as e:
                msg = f"Falha ao carregar o modelo Whisper '{cfg.model_name}': {e}"
                self._logger.exception(msg)
                log_sink.append(msg)
                sys.exit(1)

            transcriber = WhisperTranscriber(model)

            successes = 0
            failures = 0

            for video_path in tqdm(video_files, desc="Processando vídeos", unit="arquivo"):
                short_name = video_path.name
                self._logger.info(f"\n==> Processando: {short_name}")
                log_sink.append(f"\nProcessando: {short_name}")

                # Transcrição direta do arquivo de vídeo
                try:
                    self._logger.info(f"Transcrevendo '{short_name}' (modelo: {cfg.model_name}) — isso pode levar tempo...")
                    transcription = transcriber.transcribe(video_path, language="pt")
                except Exception as e:
                    err_msg = f"Erro na transcrição de '{short_name}': {e}"
                    self._logger.exception(err_msg)
                    log_sink.append(err_msg)
                    failures += 1
                    (cfg.out_dir / f"{video_path.stem}.TRANSCRIBE_ERROR.txt").write_text(err_msg, encoding="utf-8")
                    continue

                # Salva transcrição
                out_file = cfg.out_dir / f"{video_path.stem}.txt"
                if out_file.exists() and not cfg.overwrite:
                    msg = f"Arquivo {out_file.name} já existe — pulando (use --overwrite para sobrescrever)."
                    self._logger.info(msg)
                    log_sink.append(f"{out_file.name} existe — pulado.")
                else:
                    header = (f"Transcrição automática do arquivo: {short_name}\n"
                              f"Modelo: {cfg.model_name}\n"
                              f"Data: {datetime.now().isoformat()}\n"
                              f"---\n\n")
                    try:
                        out_file.write_text(header + transcription + "\n", encoding="utf-8")
                        self._logger.info(f"Transcrição salva: {out_file}")
                        log_sink.append(f"Sucesso: {out_file.name}")
                        successes += 1
                    except Exception as e:
                        err_msg = f"Falha ao salvar transcrição para '{short_name}': {e}"
                        self._logger.exception(err_msg)
                        log_sink.append(err_msg)
                        failures += 1

            summary = f"\nResumo: {successes} transcrições com sucesso, {failures} falhas."
            self._logger.info(summary)
            log_sink.append(summary)
        finally:
            log_sink.close()


# -------------------------
# Função principal
# -------------------------
def main(videos_dir: str, out_dir: str, model_name: str, overwrite: bool):
    cfg = TranscriptionConfig(
        videos_dir=Path(videos_dir),
        out_dir=Path(out_dir),
        model_name=model_name,
        overwrite=overwrite,
    )

    pipeline = TranscriptionPipeline(
        finder=DefaultVideoFinder(),
        ffmpeg_locator=EnvAndPathFFmpegLocator(),
        logger=logger,
    )
    pipeline.run(cfg)


# -------------------------
# Executável via CLI
# -------------------------
if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Transcrever todos os vídeos em videos/ para arquivos .txt em roteiros/ usando openai-whisper"
    )
    parser.add_argument("--videos-dir", type=str, default="videos", help="Pasta de vídeos (padrão: videos/)")
    parser.add_argument("--out-dir", type=str, default="roteiros", help="Pasta de saída (padrão: roteiros/)")
    parser.add_argument("--model", type=str, default="large", help="Nome do modelo Whisper (ex.: tiny, base, small, medium, large)")
    parser.add_argument("--overwrite", action="store_true", help="Se definido, sobrescreve arquivos de saída existentes")
    args = parser.parse_args()

    try:
        main(args.videos_dir, args.out_dir, args.model, args.overwrite)
    except KeyboardInterrupt:
        logger.warning("Interrompido pelo usuário.")
        sys.exit(2)
    except Exception as exc:
        logger.exception(f"Erro fatal: {exc}")
        sys.exit(1)


# -------------------------
# BLOCOS DE INSTRUÇÕES (instalação e execução)
# -------------------------
"""
INSTRUÇÕES DE INSTALAÇÃO E EXECUÇÃO
----------------------------------

1) Atualize pip (opcional, recomendado):
   python -m pip install --upgrade pip

2) Instale as dependências (exemplo recomendado):
   pip install "openai-whisper==20231117" "ffmpeg-python>=0.2.0,<0.3.0" "tqdm>=4.66.0,<5"

   OBS IMPORTANTE sobre PyTorch:
   - O pacote openai-whisper depende de PyTorch. A instalação do PyTorch pode variar
     conforme seu sistema (CPU vs GPU e versão CUDA). Exemplos:

   Para CPU-only (Linux / macOS / Windows):
     pip install torch --index-url https://download.pytorch.org/whl/cpu

   Para GPU (CUDA) — ***verifique a versão CUDA do seu driver***:
     Visite https://pytorch.org/get-started/locally/ e siga o comando indicado para
     sua plataforma/versão CUDA (o comando exato depende da sua GPU/driver).

   Se você preferir, instale PyTorch primeiro conforme instruções oficiais e então:
     pip install openai-whisper==20231117 ffmpeg-python tqdm

3) Instale o binário ffmpeg (o ffmpeg-python é apenas wrapper; você precisa do ffmpeg):
   - Linux (Debian/Ubuntu):
       sudo apt update
       sudo apt install ffmpeg
   - macOS (Homebrew):
       brew install ffmpeg
   - Windows:
       - Instale via Chocolatey (se tiver):
           choco install ffmpeg
       - Ou baixe o binário em: https://ffmpeg.org/download.html e adicione ao PATH

4) Estrutura de pastas:
   - Crie uma pasta chamada `videos/` no mesmo diretório do script e coloque seus vídeos lá.
   - O script criará `roteiros/` automaticamente (ou use --out-dir para mudar).

5) Executando o script:
   - Em qualquer sistema (Windows/Linux/macOS), abra um terminal na pasta do script e execute:

     python transcrever_videos.py
     # ou, por exemplo, com modelo menor/mais rápido:
     python transcrever_videos.py --model small

     Para sobrescrever transcrições existentes:
     python transcrever_videos.py --overwrite

     Para mudar pastas:
     python transcrever_videos.py --videos-dir caminho/para/videos --out-dir caminho/para/roteiros

6) Observações e dicas:
   - Modelos maiores (ex.: "large") são mais precisos em geral, especialmente para áudio ruidoso,
     mas exigem muito mais RAM/VRAM e tempo. Se você estiver em CPU ou tiver pouca memória,
     experimente "base" ou "small".
   - Se seu áudio estiver em português, usar `language='pt'` (como no script) melhora resultados.
   - O primeiro uso fará o download do(s) pesos do modelo — tempo e espaço em disco requeridos.
   - Se quiser processar muitos vídeos regularmente, considere GPU e/ou usar modelos menores.

7) Logs:
   - O script grava logs em: roteiros/transcription_log.txt

FIM DAS INSTRUÇÕES
"""
