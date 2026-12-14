# AFC Tactical: plano de jogo (v2, revisado após a pesquisa)

## O que a pesquisa mostrou
- **Existem dois formatos.** Na liga virtual e no caminho "Harness" do workshop você só escreve o prompt de
  cada jogador e escolhe o modelo. Nos caminhos "Local" e "CloudShell" do workshop você faz deploy de código
  próprio no AgentCore, e esse código pode aplicar regras determinísticas além do LLM. Um grupo da AWS China
  que pré-testou o workshop fez exatamente isso ("prompts suggest, code enforces").
- **Latência decide jogos.** Ticks de ~2 s, partidas de 2 min no torneio do dia. Respostas acima de ~1 s
  arriscam perder a jogada. O blog da Strands fala em limite de 1 s; o guia do workshop, em 5 s.
- **O LLM ignora o prompt com frequência.** O grupo chinês mediu que regras que só existiam no prompt foram
  ignoradas em ~40% dos casos (0 MARK em 370 comandos, mesmo com o prompt mandando marcar).
- **Na final do re:Invent** os jogos tiveram muitos gols (7-3, 14-5), muitos chutes de longe, goleiros
  decisivos ("goleiro que sai da área perde"), troca de passe para trás e depois para frente para não perder
  a bola, e ninguém usou o técnico ao vivo: os agentes jogaram sozinhos.
- **O 1º colocado geral da liga virtual** (63V-7D, Nova + instruções em inglês simples) só colocava uma mudança
  em jogo oficial se ela ganhasse nos números contra os bots de treino. "A maioria não ganha."
- **Os organizadores dizem** que a maior alavanca é variedade de comandos: times que só passam perdem.

## A estratégia
**Formato com código (Local/CloudShell): este time, modo híbrido.**
1. Toda jogada, `lib/tactics.py` calcula uma recomendação em ~1 ms: quem pressiona, melhor passe, espaço livre.
2. **Momentos decisivos em código, sem esperar o LLM:** chute quando o portador está no alcance, goleiro com
   a bola e disputa de bola de perto.
3. Nas demais jogadas o **LLM decide**, recebendo o estado resumido e a recomendação, com limite de 0,8 s.
   Se atrasar, responder lixo ou dar um comando impossível (chutar sem a bola, goleiro saindo da área, dois
   jogadores na mesma bola), vale a recomendação.
4. Modelos: GK/DEF com Nova Micro (mais rápido), MID/FWD com Nova Lite. Histórico zerado a cada jogada,
   no máximo 120 tokens de saída.
5. Cada decisão gera uma linha `DECISION {...}` no CloudWatch: quem decidiu (llm/engine/veto), por quê e em quantos ms.

**Formato só prompt (Harness/portal): `PROMPTS.md`.** As mesmas ideias viram regras explícitas e numéricas
(zonas por coordenada x, um só jogador na bola, chutar logo quando estiver perto do gol, goleiro preso na linha),
porque modelos pequenos não fazem bem contas vagas.

Variável `PLAY_MODE` no runtime: `hybrid` (padrão), `engine` (só código) ou `llm` (só LLM, sem vetos).

## Cronograma do dia
| Hora | O que fazer |
|---|---|
| 9:00 | Credenciamento. Login na conta AWS e no Player Portal |
| 9:30 | Pergunte: (1) dá para usar o caminho Local/CloudShell com código próprio? (2) qual o limite de tempo de resposta? (3) o técnico aceita texto livre ou só instruções prontas? |
| 10:00 | Deploy do balanced oficial primeiro (valida conta e ARNs). Depois, se houver código: `cd ai-team-afc-tactical && python deploy_all.py`. Se for só prompt: cole os prompts de `PROMPTS.md` |
| 10:30 | Registre os ARNs, dê nomes aos jogadores e escolha a formação 1-1-1-2 (o papel vem do código/prompt, não da formação). Rode "Test your agents" |
| 11:00 | Treinos: pelo menos 2 jogos contra cada bot (Benchmark, Total Attack, Fort Knox). **Anote placar e latência**. Só mantenha uma mudança se ela ganhar nos números |
| 12:00 | Almoço. Último redeploy até 12:45 (o deploy leva ~10 min) |
| 13:00+ | Torneio. Não mexa em nada salvo bug grave |

## O que olhar nos treinos
1. Latência por posição no relatório: acima de ~900 ms, troque o modelo dessa posição por um mais rápido.
2. Nos logs `DECISION`: muitos `llm-timeout`? Suba `LLM_TIMEOUT` ou use um modelo mais rápido. Muitos `veto`?
   O prompt está levando o modelo a erros; ajuste em `lib/prompts.py`.
3. Lado do chute: se a bola vai para o lado do goleiro, inverta `aim_left_is_pos_y` em `lib/tactics.py`.
4. Se tomamos gols de longe: aumente `goal_half_width`. Se chutamos e perdemos a bola de longe: diminua `shoot_range`.
5. Compare `PLAY_MODE=hybrid` com `engine` em 2 ou 3 jogos cada. Fique com o que vencer.

## Técnico ao vivo
Todo mundo em campo ouve o técnico, inclusive o adversário. Nossos agentes só obedecem mensagens que começam
com `#afc` (`#afc ataque`, `#afc defesa`, `#afc press`, `#afc normal`). Os finalistas não usaram o técnico.
Use só para "ataque" no fim se estiver perdendo, ou "defesa" se estiver ganhando.

## Arquivos
- `../lib/tactics.py`: motor tático (ajustes no `CFG`)
- `../lib/hybrid.py`: LLM + código (momentos decisivos, vetos, limite de tempo, log)
- `../lib/prompts.py`: system prompts do modo híbrido
- `PROMPTS.md`: prompts para o formato só prompt
- `test_tactics.py`, `test_hybrid.py`: testes offline (`py test_tactics.py`, `py test_hybrid.py`)
