# Resources Scraper

Pipeline automatizado para descobrir, coletar e organizar recursos gratuitos de aprendizado de programação.

O projeto combina uma lista curada manualmente com buscas na API do GitHub por repositórios educacionais, aplica filtros de licença e qualidade e gera um catálogo em Markdown e em JSON. A execução roda em Python e é agendada pelo GitHub Actions.

## Funcionalidades

- Catálogo curado de recursos gratuitos (documentação, cursos, livros online, exercícios).
- Busca no GitHub por repositórios educacionais, em inglês e em português (categoria própria).
- Filtro por licença aprovada (allowlist SPDX).
- Filtros de qualidade: o repositório precisa ter ao menos um tópico educacional (`tutorial`, `course`, `curso`, `learn`...), descrição em alfabeto latino (corte de 15% de caracteres não latinos) e atividade recente; são descartados arquivados, forks, sem descrição, com poucas estrelas e com nomes/tópicos de listas, dumps ou fora de escopo (`awesome`, `interview`, `agent`, `claude`, `free-programming-books`...) e com palavras de assuntos fora do foco ou de espanhol na descrição (`crypto`, `trading`, `keylogger`, `desde cero`...).
- Limite de resultados por busca, para nenhuma categoria dominar o catálogo.
- Deduplicação de URLs (ignora `http`/`https`, `www.`, barra final, fragmento, parâmetros `utm_*` e, no GitHub, maiúsculas/minúsculas). Se um repositório aparece em uma busca em inglês e em uma em português, fica em "Em português".
- Ordenação por categoria: curados primeiro (ordem alfabética), depois repositórios do GitHub por faixa de estrelas e, dentro da faixa, por nome.
- Escape de Markdown em títulos e descrições; URLs que não sejam `http(s)` são descartadas.
- Retry com backoff exponencial, respeitando `Retry-After` e os limites de taxa da API.
- Verificação informativa de links quebrados nos recursos curados.
- Saída em Markdown (leitura) e JSON (consumo por sites e scripts), ambas em `data/`.
- Testes automatizados, sem acesso à rede.
- Execução agendada pelo GitHub Actions.

## Estrutura do projeto

```text
resources-scraper/
│
├── main.py
├── requirements.txt
├── config.json
├── test_resources.py
├── .gitignore
│
├── data/
│   ├── resources.md
│   └── resources.json
│
└── .github/
    └── workflows/
        └── resources.yml
```

## Categorias

- Python
- JavaScript
- HTML e CSS
- SQL e bancos de dados
- Algoritmos e estruturas de dados
- Desenvolvimento web
- Git e ferramentas
- Fundamentos de computação
- Em português (repositórios do GitHub em português)

## Como a coleta funciona

1. Carrega os recursos curados de `config.json`.
2. Executa cada busca do GitHub com qualificadores no servidor (`topic:`, `archived:false`, `stars:>=N`, `pushed:>=data`). As buscas por assunto usam `topic:` (ex.: `topic:python topic:tutorial`), o que garante o tema e o tópico educacional; as buscas em português combinam texto e tópicos.
3. Filtra no código: licença na allowlist, tópico educacional (`required_topics`), descrição em alfabeto latino, ausência de `exclude_text_terms`, não ser fork/arquivado, ser recente e não conter termos excluídos. Cada busca mantém só os primeiros resultados por estrelas (`github_max_per_search`, ou `max_results` na própria busca).
4. Remove duplicados e ordena.
5. Compara o resultado com `data/resources.md` e `data/resources.json` atuais, ignorando a data de geração. **Cada arquivo só é regravado se o conteúdo mudou**; sem mudanças, não há commit.

### Falhas na coleta

Se qualquer busca do GitHub falhar (rate limit, erro 5xx, timeout ou `incomplete_results`) mesmo após as tentativas, ou se o total de repositórios aprovados ficar abaixo de `min_github_resources`, a execução **termina com erro e não altera nenhum dos dois arquivos**. O workflow falha e o GitHub avisa, em vez de commitar um catálogo reduzido.

Erros 403 sem sinal de rate limit (nos headers ou na mensagem de rate limit secundário) não são repetidos. Esperas maiores que `max_retry_wait_seconds` também falham imediatamente.

### Estrelas

O Markdown mostra faixas (`300+`, `1k+`) e o JSON traz o limite inferior da faixa (`stars_min`: 300, 1000), em vez do número exato, para que a variação diária de estrelas não gere commits desnecessários. A ordenação também usa a faixa, com desempate por nome; o valor exato só define quais repositórios entram no limite de cada busca.

## Requisitos

- Python 3.10+
- pip
- Git

## Instalação

Clone o repositório:

```bash
git clone https://github.com/liberstack/resources-scraper.git
cd resources-scraper
```

Crie um ambiente virtual:

```bash
python -m venv .venv
```

Ative no Windows:

```powershell
.\.venv\Scripts\Activate.ps1
```

Ative no Linux/macOS:

```bash
source .venv/bin/activate
```

Instale as dependências:

```bash
pip install -r requirements.txt
```

## Uso

```bash
python main.py
```

Os catálogos são salvos em:

```text
data/resources.md
data/resources.json
```

Autenticação é opcional, mas recomendada para evitar limites de taxa. Se a variável de ambiente `GITHUB_TOKEN` existir, ela é usada automaticamente (o workflow já a fornece):

```bash
export GITHUB_TOKEN=seu_token   # Linux/macOS
$env:GITHUB_TOKEN = "seu_token" # PowerShell
```

Código de saída: `0` em sucesso (com ou sem mudanças) e `1` em coleta incompleta.

## Configuração

Tudo é controlado por `config.json`:

| Chave | Descrição |
| --- | --- |
| `request_timeout_seconds` | Timeout de cada requisição. |
| `request_delay_seconds` | Pausa entre buscas do GitHub. |
| `max_retries` | Tentativas extras por requisição. |
| `retry_backoff_seconds` | Base do backoff exponencial. |
| `max_retry_wait_seconds` | Espera máxima aceita antes de desistir. |
| `check_curated_links` | Verifica links dos curados e imprime avisos (não altera o catálogo). |
| `github_per_page` | Resultados pedidos por busca antes dos filtros (máximo da API: 100). |
| `github_max_per_search` | Máximo de repositórios mantidos por busca depois dos filtros. Cada busca pode sobrescrever com `max_results`. |
| `min_stars` | Mínimo de estrelas. |
| `max_days_since_push` | Idade máxima do último push. |
| `min_github_resources` | Mínimo de repositórios aprovados; abaixo disso a coleta falha. |
| `required_topics` | O repositório precisa ter pelo menos um destes tópicos (em minúsculas). Vazio desativa o filtro. |
| `exclude_terms` | Termos que descartam repositórios pelo nome ou tópicos. Casam com palavras delimitadas por `-`, `_`, `/` etc., com plural opcional (`agent` pega `ai-agents`, não `reagent`). |
| `exclude_term_exceptions` | Expressões ignoradas ao aplicar `exclude_terms` (ex.: `user-agent`). |
| `exclude_text_terms` | Palavras inteiras que descartam repositórios quando aparecem no nome, descrição ou tópicos. |
| `allowed_spdx_licenses` | Licenças SPDX aprovadas. |
| `curated_resources` | Recursos curados manualmente. |
| `github_searches` | Consultas do GitHub (`query` e `category`). |

Com ~16 buscas por execução, rodar localmente exige `GITHUB_TOKEN` (sem token o limite da API é de 10 buscas por minuto e a coleta aborta).

As queries não fixam licença (o filtro de licença é feito exclusivamente pela allowlist) e, quando usam texto, buscam apenas em nome e descrição, não no README.

Se a coleta falhar com "poucos repositórios passaram nos filtros", afrouxe `required_topics`, `min_stars` ou `min_github_resources`.

## Testes

```bash
python -m unittest -v
```

Os testes cobrem, sem usar a rede:

- Filtro de licença e filtros de qualidade (tópicos obrigatórios, termos excluídos por palavra inteira, idioma)
- Normalização e deduplicação de URLs, descarte de URLs inseguras
- Ordenação e geração do Markdown (incluindo escape)
- Retry/backoff (503, `Retry-After`, 403 simples, limite de espera, erros de conexão)
- Busca no GitHub e coleta completa com sessão simulada, incluindo limites por busca
- Falha parcial de busca e rendimento suspeito abortando a coleta
- Verificação de links
- Saída JSON: estrutura, normalização, URLs inseguras, acentos e comparação sem a data
- `main()`: não sobrescreve os arquivos em caso de erro, cria ambos na primeira execução e não regrava sem mudanças
- Consistência do `config.json`

## GitHub Actions

Workflow:

```text
.github/workflows/resources.yml
```

Jobs:

1. `test`: roda os testes em todo push (exceto mudanças só em `data/`), em pull requests, no agendamento e na execução manual.
2. `collect-resources`: só no agendamento ou na execução manual, e só se os testes passarem. Coleta os recursos (falha sem alterar nada se a coleta estiver incompleta) e commita `data/resources.md` e `data/resources.json` somente se houve mudança.

### Agendamento

Roda a cada 12 horas. A execução manual está disponível pela interface do GitHub Actions (`workflow_dispatch`). O agendamento usa UTC.

## Saída

### `data/resources.md`

Catálogo para leitura, agrupado por categoria. Para cada recurso: título e URL, descrição, tipo, acesso, licença, fonte e faixa de estrelas (repositórios do GitHub).

### `data/resources.json`

Os mesmos recursos, na mesma ordem, para consumo por outros projetos:

```json
{
  "generated_at": "2026-12-15 12:00 UTC",
  "total": 1,
  "resources": [
    {
      "title": "MDN Web Docs",
      "url": "https://developer.mozilla.org/pt-BR/",
      "category": "Desenvolvimento web",
      "description": "Documentação e guias de aprendizagem para tecnologias da Web.",
      "kind": "Documentação / tutorial",
      "access": "Gratuito para estudar",
      "license": "Consulte a licença de cada conteúdo",
      "source": "MDN",
      "origin": "curated",
      "stars_min": null
    }
  ]
}
```

- `origin`: `curated` (lista manual) ou `github` (busca automática).
- `stars_min`: limite inferior da faixa de estrelas; `null` para curados.
- Textos vêm sem escape de Markdown (o escape existe só no `.md`).

## Tecnologias

- Python
- Requests
- API REST do GitHub
- GitHub Actions
- JSON
- Markdown
- unittest

## Licença

Consulte as licenças e os termos de uso de cada recurso na fonte original. A licença do próprio projeto deve ser definida separadamente.

---

**resources-scraper**: descoberta e curadoria automatizadas de recursos gratuitos para aprender programação.