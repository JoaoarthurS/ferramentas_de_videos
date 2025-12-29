"""Ferramenta para analisar estilo de roteiros existentes e gerar novos roteiros usando a API OpenAI.

Fluxos principais:
1. Analisar diretório de roteiros e gerar um perfil de estilo (JSON)
2. Gerar um novo roteiro a partir de uma ideia usando o perfil de estilo
3. Gerar um roteiro "auto" (sem ideia fornecida) apenas baseado no estilo aprendido
4. Exportar dataset JSONL básico para eventual fine-tuning manual (opcional)

Variáveis de ambiente esperadas:
  OPENAI_API_KEY  -> chave da API

Exemplos de uso:
  python cria_roteiro.py --analisar
  python cria_roteiro.py --ideia "video sobre hábitos saudáveis para iniciantes"
  python cria_roteiro.py --auto
  python cria_roteiro.py --ideia "como organizar tempo" --variantes 3
  python cria_roteiro.py --export-finetune dataset.jsonl

Observação: Este script não realiza fine-tuning real (que hoje exige endpoints específicos). Ele cria um "perfil de estilo" que é usado como prompt sistemático.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import List, Dict, Any, Iterable

try:
	from dotenv import load_dotenv  # type: ignore
	load_dotenv()
except Exception:  # pragma: no cover - opcional
	pass

try:
	from openai import OpenAI  # Novo client (>=1.x)
except ImportError:  # pragma: no cover
	OpenAI = None  # type: ignore


ROTEIROS_DIR = Path("roteiros")
PERFIL_JSON = Path("perfil_estilo.json")


@dataclass
class PerfilEstilo:
	total_roteiros: int
	tamanho_medio_palavras: float
	tamanho_mediano_palavras: float
	media_linhas: float
	secao_cabecalho_freq: float
	secao_chamada_acao_freq: float
	top_palavras: List[Dict[str, Any]]
	comuns_inicios_linha: List[str]
	padrao_estrutura: List[str]
	exemplo_fragmento: str

	@staticmethod
	def from_textos(textos: List[str]) -> "PerfilEstilo":
		palavras_por_texto = [tokenizar_palavras(t) for t in textos]
		tamanhos = [len(p) for p in palavras_por_texto]
		linhas_lists = [t.splitlines() for t in textos]
		linhas_counts = [len(ls) for ls in linhas_lists]

		# Frequência de possíveis seções
		cabecalho_regex = re.compile(r"(?i)introdu[cç][aã]o|início|bem[- ]?vindo")
		chamada_acao_regex = re.compile(r"(?i)inscreva|curta|compartilhe|siga|deixe seu like")
		cabecalho_hits = sum(1 for t in textos if cabecalho_regex.search(t))
		calltoaction_hits = sum(1 for t in textos if chamada_acao_regex.search(t))

		freq_palavras: Dict[str, int] = {}
		for tokens in palavras_por_texto:
			for w in tokens:
				if len(w) <= 2:
					continue
				freq_palavras[w] = freq_palavras.get(w, 0) + 1
		top_palavras = sorted(freq_palavras.items(), key=lambda x: x[1], reverse=True)[:30]

		inicios: Dict[str, int] = {}
		for linhas in linhas_lists:
			for ln in linhas:
				s = ln.strip()
				if not s:
					continue
				primeira = s.split(" ")[0].lower()
				inicios[primeira] = inicios.get(primeira, 0) + 1
		comuns_inicios = [w for w, _ in sorted(inicios.items(), key=lambda x: x[1], reverse=True)[:15]]

		# Inferir uma estrutura simples baseada em palavras-chave de seções
		possiveis_secoes = [
			(r"(?i)introdu[cç][aã]o|in[ií]cio", "Introducao"),
			(r"(?i)problema|desafio", "Problema"),
			(r"(?i)dica|passo|etapa", "Dicas/Passos"),
			(r"(?i)exemplo|caso", "Exemplos"),
			(r"(?i)resumo|conclus[aã]o|final", "Conclusao"),
			(r"(?i)inscreva|curta|compartilhe|siga", "ChamadaAcao"),
		]
		estrutura_contagem: Dict[str, int] = {lbl: 0 for _, lbl in possiveis_secoes}
		for t in textos:
			for pattern, label in possiveis_secoes:
				if re.search(pattern, t):
					estrutura_contagem[label] += 1
		padrao_estrutura = [lbl for lbl, cnt in estrutura_contagem.items() if cnt > 0]

		exemplo_fragmento = extrair_fragmento(textos)

		return PerfilEstilo(
			total_roteiros=len(textos),
			tamanho_medio_palavras=float(statistics.fmean(tamanhos) if tamanhos else 0),
			tamanho_mediano_palavras=float(statistics.median(tamanhos) if tamanhos else 0),
			media_linhas=float(statistics.fmean(linhas_counts) if linhas_counts else 0),
			secao_cabecalho_freq=percent(cabecalho_hits, len(textos)),
			secao_chamada_acao_freq=percent(calltoaction_hits, len(textos)),
			top_palavras=[{"palavra": w, "freq": f} for w, f in top_palavras],
			comuns_inicios_linha=comuns_inicios,
			padrao_estrutura=padrao_estrutura,
			exemplo_fragmento=exemplo_fragmento,
		)


def percent(a: int, b: int) -> float:
	return round((a / b) * 100, 2) if b else 0.0


def tokenizar_palavras(texto: str) -> List[str]:
	return re.findall(r"[\wÀ-ÖØ-öø-ÿ]+", texto.lower())


def ler_roteiros(diretorio: Path = ROTEIROS_DIR) -> List[str]:
	textos = []
	if not diretorio.exists():
		return textos
	for p in sorted(diretorio.glob("*.txt")):
		try:
			textos.append(p.read_text(encoding="utf-8"))
		except Exception as e:  # pragma: no cover
			print(f"[WARN] Falha ao ler {p.name}: {e}")
	return textos


def extrair_fragmento(textos: List[str], max_chars: int = 450) -> str:
	for t in textos:
		frag = t.strip().splitlines()
		frag = [l for l in frag if l.strip()]
		if frag:
			joined = " ".join(frag)[:max_chars]
			return joined
	return ""


def salvar_perfil(perfil: PerfilEstilo, caminho: Path = PERFIL_JSON) -> None:
	caminho.write_text(json.dumps(asdict(perfil), ensure_ascii=False, indent=2), encoding="utf-8")
	print(f"[OK] Perfil salvo em {caminho}")


def carregar_perfil(caminho: Path = PERFIL_JSON) -> Dict[str, Any]:
	if not caminho.exists():
		raise FileNotFoundError("Perfil não encontrado. Rode --analisar antes.")
	return json.loads(caminho.read_text(encoding="utf-8"))


def montar_prompt_sistema(perfil: Dict[str, Any]) -> str:
	return (
		"Você é um roteirista que escreve novos roteiros seguindo o estilo extraído."\
		"\nResumo do estilo (não repita literalmente, apenas incorpore):"\
		f"\nRoteiros analisados: {perfil.get('total_roteiros')}"\
		f"\nTamanho médio (palavras): {perfil.get('tamanho_medio_palavras'):.0f}"\
		f"\nEstrutura detectada: {', '.join(perfil.get('padrao_estrutura', []))}"\
		f"\nPalavras frequentes (indicativas de tom): {', '.join(p['palavra'] for p in perfil.get('top_palavras', [])[:10])}"\
		f"\nExemplo fragmento: {perfil.get('exemplo_fragmento','')[:280]}"\
		"\nRequisitos: mantenha clareza, coesão, ritmo envolvente, evite repetição literal, inclua CTA natural se condizente."\
		"\nFormato: use seções claras, parágrafos curtos, pode usar bullet points quando listar passos."\
	)


def gerar_roteiro(ideia: str | None, perfil: Dict[str, Any], model: str, variantes: int = 1) -> List[str]:
	if OpenAI is None:
		raise RuntimeError("Biblioteca openai não instalada. Execute: pip install openai")
	api_key = os.getenv("OPENAI_API_KEY")
	if not api_key:
		raise EnvironmentError("Defina OPENAI_API_KEY no ambiente (.env ou variavel).")
	client = OpenAI(api_key=api_key)

	sistema = montar_prompt_sistema(perfil)
	user_content = (
		f"Ideia central do roteiro: {ideia}\nGerar roteiro completo." if ideia else "Gerar roteiro completo livre coerente com o estilo."
	)

	respostas: List[str] = []
	for i in range(variantes):
		completion = client.chat.completions.create(
			model=model,
			messages=[
				{"role": "system", "content": sistema},
				{"role": "user", "content": user_content + f"\n[VARIANTE {i+1}]"},
			],
			temperature=0.85 if ideia else 0.95,
			max_tokens=1200,
			n=1,
		)
		texto = completion.choices[0].message.content.strip()
		respostas.append(texto)
	return respostas


def exportar_finetune(perfil: Dict[str, Any], textos: List[str], destino: Path):
	# Cria um dataset simples: prompt = instrução + etiqueta de estilo, completion = roteiro
	registros = []
	estilo_label = ",".join(perfil.get("padrao_estrutura", []))
	for t in textos:
		prompt = f"Gerar roteiro no estilo: {estilo_label}"
		registros.append({"messages": [
			{"role": "system", "content": "Você gera roteiros."},
			{"role": "user", "content": prompt}
		], "completion": t})
	with destino.open("w", encoding="utf-8") as f:
		for r in registros:
			f.write(json.dumps(r, ensure_ascii=False) + "\n")
	print(f"[OK] Dataset (pseudo) fine-tune gerado em {destino} ({len(registros)} linhas)")


def parse_args():
	parser = argparse.ArgumentParser(description="Analisar e gerar roteiros com base em estilo.")
	parser.add_argument("--analisar", action="store_true", help="Analisa os roteiros e salva perfil_estilo.json")
	parser.add_argument("--ideia", type=str, help="Ideia/texto base para gerar roteiro", default=None)
	parser.add_argument("--auto", action="store_true", help="Gera roteiro sem ideia (estilo livre)")
	parser.add_argument("--model", type=str, default="gpt-4o-mini", help="Modelo OpenAI a utilizar")
	parser.add_argument("--variantes", type=int, default=1, help="Número de variantes a gerar")
	parser.add_argument("--saida", type=Path, default=None, help="Arquivo para salvar roteiro(s)")
	parser.add_argument("--export-finetune", type=Path, default=None, help="Gera jsonl pseudo fine-tune")
	return parser.parse_args()


def main():
	args = parse_args()

	if args.analisar:
		textos = ler_roteiros()
		if not textos:
			print("[ERRO] Nenhum roteiro encontrado em 'roteiros/'.")
			return
		perfil = PerfilEstilo.from_textos(textos)
		salvar_perfil(perfil)
		print("Resumo:")
		print(json.dumps(asdict(perfil), ensure_ascii=False, indent=2))
		# Caso queira exportar já
		if args.export_finetune:
			exportar_finetune(asdict(perfil), textos, args.export_finetune)
		return

	if args.export_finetune and not (args.ideia or args.auto):
		# Precisamos de perfil e textos
		textos = ler_roteiros()
		if not textos:
			print("[ERRO] Sem roteiros para export.")
			return
		perfil = PerfilEstilo.from_textos(textos)
		salvar_perfil(perfil)
		exportar_finetune(asdict(perfil), textos, args.export_finetune)
		return

	if args.ideia or args.auto:
		perfil = carregar_perfil() if PERFIL_JSON.exists() else asdict(PerfilEstilo.from_textos(ler_roteiros()))
		roteiros = gerar_roteiro(args.ideia, perfil, args.model, variantes=args.variantes)
		if args.saida:
			with args.saida.open("w", encoding="utf-8") as f:
				for i, r in enumerate(roteiros, start=1):
					f.write(f"# ROTEIRO {i}\n\n{r}\n\n")
			print(f"[OK] Roteiro(s) salvo(s) em {args.saida}")
		else:
			for i, r in enumerate(roteiros, start=1):
				print(f"\n===== ROTEIRO {i} =====\n{r}\n")
		return

	print("Nenhuma ação. Use --analisar, --ideia ou --auto. --help para detalhes.")


if __name__ == "__main__":  # pragma: no cover
	main()

