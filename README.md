# Resources Scraper

Pipeline automatizado para descobrir, coletar e organizar recursos gratuitos de aprendizado de programação.

O projeto combina uma lista curada manualmente com buscas na API do GitHub por repositórios educacionais, aplica filtros de licença e qualidade e gera um catálogo em Markdown e em JSON. A execução roda em Python e é agendada pelo GitHub Actions.

## Funcionalidades

- Catálogo curado de recursos gratuitos (documentação, cursos, livros online, exercícios).
- Busca no GitHub por repositórios educacionais, em inglês e em português.
- Filtro por licença aprovada (allowlist SPDX).
- Filtros de qualidade: sem arquivados, forks, repositórios sem descrição, inativos há muito tempo, com poucas estrelas ou com nomes/tópicos de listas e dumps (`awesome`, `interview` etc.).
- Deduplicação de URLs (ignora `http`/`https`, `www.`, barra final, fragmento e parâmetros `utm_*`).
- Ordenação por categoria: curados primeiro (ordem alfabética), depois repositórios do GitHub por estrelas.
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

## Como a coleta funciona

1. Carrega os recursos curados de `config.json`.
2. Executa cada busca do GitHub com qualificadores no servidor (`archived:false`, `stars:>=N`, `pushed:>=data`).
3. Filtra no código: licença na allowlist, não ser fork, ter descrição, ser recente e não conter termos excluídos.
4. Remove duplicados e ordena.
5. Compara o resultado com `data/resources.md` e `data/resources.json` atuais, ignorando a data de geração. **Cada arquivo só é regravado se o conteúdo mudou**; sem mudanças, não há commit.

### Falhas na coleta

Se qualquer busca do GitHub falhar (rate limit, erro 5xx, timeout) mesmo após as tentativas, ou se o total de repositórios aprovados ficar abaixo de `min_github_resources`, a execução **termina com erro e não altera nenhum dos dois arquivos**. O workflow falha e o GitHub avisa, em vez de commitar um catálogo reduzido.

Erros 403 sem sinal de rate limit não são repetidos. Esperas maiores que `max_retry_wait_seconds` também falham imediatamente.

### Estrelas

O Markdown mostra faixas (`300+`, `1k+`) e o JSON traz o limite inferior da faixa (`stars_min`: 300, 1000), em vez do número exato, para que a variação diária de estrelas não gere commits desnecessários. A ordenação usa o valor real.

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
| `github_per_page` | Resultados por busca (máximo da API: 100). |
| `min_stars` | Mínimo de estrelas. |
| `max_days_since_push` | Idade máxima do último push. |
| `min_github_resources` | Mínimo de repositórios aprovados; abaixo disso a coleta falha. |
| `exclude_terms` | Termos que descartam repositórios pelo nome ou tópicos. |
| `allowed_spdx_licenses` | Licenças SPDX aprovadas. |
| `curated_resources` | Recursos curados manualmente. |
| `github_searches` | Consultas do GitHub (`query` e `category`). |

As queries não fixam licença: o filtro de licença é feito exclusivamente pela allowlist.

## Testes

```bash
python -m unittest -v
```

Os testes cobrem, sem usar a rede:

- Filtro de licença e filtros de qualidade
- Normalização e deduplicação de URLs, descarte de URLs inseguras
- Ordenação e geração do Markdown (incluindo escape)
- Retry/backoff (503, `Retry-After`, 403 simples, limite de espera, erros de conexão)
- Busca no GitHub e coleta completa com sessão simulada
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

Etapas:

1. Faz checkout do repositório.
2. Configura o Python.
3. Instala as dependências.
4. Roda os testes.
5. Coleta os recursos (falha sem alterar nada se a coleta estiver incompleta).
6. Commita `data/resources.md` e `data/resources.json` somente se houve mudança.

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