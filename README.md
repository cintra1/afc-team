# AFC Team — Agentic Football Cup

Time para o AWS Agentic Football Cup, baseado nos agentes de exemplo de
[aws-samples/sample-ai-possibilities](https://github.com/aws-samples/sample-ai-possibilities)
(licença MIT-0, ver `LICENSE`).

- `ai-team-afc-tactical/` — nosso time (modo híbrido LLM + motor tático). Comece pelo `README.md` dele.
- `ai-team-afc-tactical/PROMPTS.md` — prompts prontos para o formato só-prompt (Harness / liga virtual).
- `lib/tactics.py`, `lib/hybrid.py`, `lib/prompts.py` — motor tático, modo híbrido e prompts.
- `ai-team-strands-*` — times de exemplo originais da AWS, mantidos como referência e sparring.

Testes locais: `py ai-team-afc-tactical/test_tactics.py` e `py ai-team-afc-tactical/test_hybrid.py`.
