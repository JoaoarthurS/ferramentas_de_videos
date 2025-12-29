"""Script para renomear vídeos aplicando princípios SOLID.

Objetivo: renomear todos os arquivos de vídeo de um diretório em sequência
(v1.mp4, v2.mp4, ..., vN.mp4) com segurança e previsibilidade.

Principais características:
- SRP/Strategy: coleta e ordenação desacopladas por estratégia (nome ou data).
- DIP: operações de sistema de arquivos e logging são abstraídas por interfaces.
- OCP: fácil adicionar novas estratégias de ordenação, geradores de nomes ou backends de FS.
- LSP/ISP: componentes pequenos e substituíveis (ex.: NameGenerator, SortStrategy, FileSystem).
- Segurança: renomeação em duas fases com tentativa de rollback em caso de falha.

Uso rápido (PowerShell na pasta do projeto):
	python renomeia.py --dir videos
Dry-run:
	python renomeia.py --dir videos --dry-run
Prefixo personalizado:
	python renomeia.py --dir videos --prefix ep --start 10

Observação: Se já existirem nomes destino (ex.: v1.mp4) não relacionados aos arquivos de origem,
o script detecta o conflito na fase final e tenta reverter ao estado inicial.
"""

from __future__ import annotations

import argparse
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import List, Tuple, Iterable, Protocol, runtime_checkable


VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"}


# ----------------------------
# Interfaces e abstrações (DIP)
# ----------------------------

@runtime_checkable
class Logger(Protocol):
	def info(self, msg: str) -> None: ...
	def error(self, msg: str) -> None: ...
	def debug(self, msg: str) -> None: ...


class ConsoleLogger:
	"""Logger simples que respeita o nível de verbosidade."""

	def __init__(self, verbose: bool = True) -> None:
		self._verbose = verbose

	def info(self, msg: str) -> None:
		print(msg)

	def error(self, msg: str) -> None:
		print(msg, file=sys.stderr)

	def debug(self, msg: str) -> None:
		if self._verbose:
			print(msg)


@runtime_checkable
class FileSystem(Protocol):
	def list_videos(self, directory: Path) -> List[Path]: ...
	def rename(self, src: Path, dst: Path) -> None: ...
	def exists(self, path: Path) -> bool: ...


class LocalFileSystem:
	"""Implementação concreta de acesso ao sistema de arquivos local."""

	def list_videos(self, directory: Path) -> List[Path]:
		return [p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS]

	def rename(self, src: Path, dst: Path) -> None:
		src.rename(dst)

	def exists(self, path: Path) -> bool:
		return path.exists()


@runtime_checkable
class SortStrategy(Protocol):
	def sort(self, files: List[Path]) -> List[Path]: ...


class NameSortStrategy:
	def sort(self, files: List[Path]) -> List[Path]:
		return sorted(files, key=lambda p: p.name.lower())


class DateSortStrategy:
	def sort(self, files: List[Path]) -> List[Path]:
		return sorted(files, key=lambda p: p.stat().st_mtime)


class VideoCollector:
	"""Responsável apenas por coletar e ordenar vídeos (SRP)."""

	def __init__(self, fs: FileSystem, sorter: SortStrategy) -> None:
		self._fs = fs
		self._sorter = sorter

	def collect(self, directory: Path) -> List[Path]:
		files = self._fs.list_videos(directory)
		return self._sorter.sort(files)


@runtime_checkable
class NameGenerator(Protocol):
	def build_name(self, source: Path, number: int) -> str: ...


class SequentialNameGenerator:
	"""Gera nomes sequenciais preservando a extensão em minúsculo."""

	def __init__(self, prefix: str = "v") -> None:
		self._prefix = prefix

	def build_name(self, source: Path, number: int) -> str:
		return f"{self._prefix}{number}{source.suffix.lower()}"


@dataclass(frozen=True)
class RenameConfig:
	directory: Path
	prefix: str
	start: int
	dry_run: bool
	verbose: bool
	sort: str


class SafeRenamer:
	"""Executa renomeação em duas fases com rollback em caso de falha.

	- Fase 1: origem -> temporário (UUID)
	- Fase 2: temporário -> destino final
	"""

	def __init__(self, fs: FileSystem, logger: Logger) -> None:
		self._fs = fs
		self._log = logger

	def plan(self, files: List[Path], namegen: NameGenerator, start: int) -> List[Tuple[Path, Path]]:
		pairs: List[Tuple[Path, Path]] = []
		n = start
		for src in files:
			new_name = namegen.build_name(src, n)
			dest = src.with_name(new_name)
			pairs.append((src, dest))
			n += 1
		return pairs

	def rename(self, pairs: List[Tuple[Path, Path]], dry_run: bool) -> None:
		if not pairs:
			self._log.info("Nenhum arquivo de vídeo encontrado para renomear.")
			return

		# Preparar entradas com caminhos temporários
		class Entry:
			__slots__ = ("src", "temp", "dest")

			def __init__(self, src: Path, temp: Path, dest: Path) -> None:
				self.src = src
				self.temp = temp
				self.dest = dest

		entries: List[Entry] = []
		for src, dest in pairs:
			temp = src.with_name(f".__tmp_{uuid.uuid4().hex}{src.suffix.lower()}")
			entries.append(Entry(src, temp, dest))

		# Fase 1: origem -> temp
		moved_to_temp: List[Entry] = []
		try:
			for e in entries:
				self._log.debug(f"TEMP: {e.src.name} -> {e.temp.name}")
				if not dry_run:
					self._fs.rename(e.src, e.temp)
				moved_to_temp.append(e)
		except Exception as exc:
			self._log.error(f"Falha na fase temporária: {exc!r}. Tentando reverter...")
			if not dry_run:
				for e in reversed(moved_to_temp):
					try:
						if self._fs.exists(e.temp):
							self._fs.rename(e.temp, e.src)
					except Exception as exc2:  # pragma: no cover - melhor esforço
						self._log.error(f"Falha ao reverter {e.temp.name} -> {e.src.name}: {exc2!r}")
			return

		# Fase 2: temp -> destino
		finalized: List[Entry] = []
		try:
			for e in entries:
				if self._fs.exists(e.dest) and not dry_run:
					raise FileExistsError(f"Já existe o arquivo de destino {e.dest.name}")
				self._log.debug(f"FINAL: {e.temp.name} -> {e.dest.name}")
				if not dry_run:
					self._fs.rename(e.temp, e.dest)
				finalized.append(e)
		except Exception as exc:
			self._log.error(f"Falha na fase final: {exc!r}. Tentando reverter...")
			if not dry_run:
				# Reverter o que já foi finalizado e o que ficou em temp
				for e in reversed(entries):
					try:
						if e in finalized:
							if self._fs.exists(e.dest):
								self._fs.rename(e.dest, e.src)
						else:
							if self._fs.exists(e.temp):
								self._fs.rename(e.temp, e.src)
					except Exception as exc2:  # pragma: no cover - melhor esforço
						self._log.error(f"Falha ao reverter {e.dest.name if e in finalized else e.temp.name}: {exc2!r}")
			return

		self._log.info("Concluído." if not dry_run else "Dry-run concluído (nenhuma alteração feita).")


def parse_args(argv: List[str]) -> argparse.Namespace:
	parser = argparse.ArgumentParser(description="Renomeia vídeos em sequência (v1, v2, ...)")
	parser.add_argument("--dir", default="videos", help="Diretório contendo os vídeos (padrão: videos)")
	parser.add_argument("--prefix", default="v", help="Prefixo do arquivo final (padrão: v)")
	parser.add_argument("--start", type=int, default=1, help="Número inicial (padrão: 1)")
	parser.add_argument("--sort", choices=["name", "date"], default="name", help="Critério de ordenação: name ou date (padrão: name)")
	parser.add_argument("--dry-run", action="store_true", help="Mostra o que será feito sem renomear")
	parser.add_argument("--no-verbose", action="store_true", help="Menos saída (apenas resumo)")
	return parser.parse_args(argv)


def build_sort_strategy(kind: str) -> SortStrategy:
	if kind == "name":
		return NameSortStrategy()
	if kind == "date":
		return DateSortStrategy()
	raise ValueError("Valor inválido para --sort. Use 'name' ou 'date'.")


def main(argv: List[str] | None = None) -> int:
	ns = parse_args(argv or sys.argv[1:])
	diretorio = Path(ns.dir)
	if not diretorio.exists() or not diretorio.is_dir():
		print(f"Diretório não encontrado: {diretorio}", file=sys.stderr)
		return 1

	cfg = RenameConfig(
		directory=diretorio,
		prefix=ns.prefix,
		start=ns.start,
		dry_run=ns.dry_run,
		verbose=not ns.no_verbose,
		sort=ns.sort,
	)

	logger = ConsoleLogger(verbose=cfg.verbose)
	fs: FileSystem = LocalFileSystem()
	sorter = build_sort_strategy(cfg.sort)
	collector = VideoCollector(fs, sorter)
	namegen: NameGenerator = SequentialNameGenerator(prefix=cfg.prefix)
	renamer = SafeRenamer(fs, logger)

	files = collector.collect(cfg.directory)
	pairs = renamer.plan(files, namegen, cfg.start)

	if cfg.verbose:
		print("Plano de renomeação:")
		for src, dst in pairs:
			print(f"  {src.name} -> {dst.name}")
	else:
		print(f"Encontrados {len(pairs)} arquivos. Prefixo='{cfg.prefix}' início={cfg.start} sort={cfg.sort} dry_run={cfg.dry_run}")

	renamer.rename(pairs, dry_run=cfg.dry_run)
	return 0


if __name__ == "__main__":  # pragma: no cover
	raise SystemExit(main())

