# Sistema de Passagens

Aplicação web em português do Brasil para administrar empresas, viagens, passagens e lançamentos de caixa. A interface funciona em navegadores de desktop e celular.

## Execução local no Windows

Se o ambiente local e o banco já estiverem instalados, clique duas vezes em **Iniciar Passagens.cmd** e abra [o sistema](http://127.0.0.1:8000). Mantenha a janela do servidor aberta enquanto usa a aplicação.

São necessários Python 3.11 ou superior, PostgreSQL 17 e um navegador. Para uma nova instalação, crie um banco pertencente ao usuário da aplicação e configure ATAC_DATABASE_URL no formato postgresql://usuario:senha@localhost:5432/banco. No PowerShell, a partir da pasta do projeto, execute os comandos abaixo.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m flask --app app init-db --demo
$env:ATAC_DEMO = '1'
.\.venv\Scripts\python.exe app.py
```

Abra [http://127.0.0.1:8000](http://127.0.0.1:8000). A inicialização insere os dados de demonstração em um banco vazio.

| Usuário de teste | Senha | Acesso |
| --- | --- | --- |
| `admin` | `Passagens2026!` | Administração e operação em ATAC e Rota Norte |
| `operador` | `Passagens2026!` | Operação em ATAC |

O administrador seleciona a empresa no topo da tela. Cada empresa tem suas próprias rotas, equipes, viagens, passagens e caixa. O operador só acessa empresas vinculadas à sua conta. Os cadastros de Empresas e Parâmetros são restritos ao administrador.

## Fluxo da bilheteria

1. Crie um movimento a partir de uma autorização ativa. A autorização informa as vagas e a equipe do veículo.
2. Libere o movimento para emitir passagens em dinheiro, cartão, com isenção ou com taxa de parceiro. As reservas reduzem as vagas disponíveis. O cancelamento de uma passagem devolve a vaga e recalcula o total.
3. Escolha a rota e clique na forma de pagamento ou pressione F6 (dinheiro), F7 (cartão), F8 (isento) ou F11 (parceiro). A passagem entra na lista imediatamente. O servidor envia o comprovante de 80 mm à impressora. Se nenhuma fila estiver disponível ou o envio falhar, o navegador baixa o PDF. A via original também fica disponível na consulta da passagem.
4. Feche o movimento para encerrar a venda. Se houver valor a receber, gere um lançamento em uma conta e categoria da empresa. O sistema desconta as taxas de pagamento no total líquido e desconta desse total a taxa da associação e a taxa adicional para calcular o valor a receber.
5. Um movimento aberto pode ser excluído. Um movimento fechado pode ser cancelado antes de gerar um lançamento no caixa. Se for preciso cancelar depois da geração, exclua primeiro o lançamento vinculado.

Os cadastros de Empresas, Parâmetros, Rotas, Motoristas, Cobradores, Autorizações, Categorias, Contas, Caixa, Motivos, Proprietários e Suspensões ficam no menu lateral. Em uma tela estreita, abra o menu pelo botão no topo.

## Banco de dados

O arquivo `schema.sql` adapta as 17 tabelas do SQL Server anexado ao PostgreSQL e inclui quatro tabelas de apoio. Todas as tabelas usam uma chave primária `id` gerada automaticamente. Os formulários e listas mostram nomes e descrições. Os números de viagem e de passagem têm numeração própria por empresa. A autorização aceita o número do documento e pode ser identificada pela placa.

Para importar um banco SQLite anterior, interrompa as gravações na origem e execute `python -m flask --app app importar-sqlite CAMINHO_DO_SQLITE` com o PostgreSQL de destino vazio. A instalação local já migrada usa a conexão de `instance/database.url`. Mantenha esse arquivo privado.

## Publicação em um servidor web

A entrada WSGI é `app:app`. O projeto inclui Waitress para execução em Windows ou Linux. Em Linux, substitua o caminho `.\.venv\Scripts\python.exe` por `.venv/bin/python`. Para uso em servidor, configure as variáveis abaixo no serviço, configure backups do PostgreSQL e encaminhe as conexões HTTPS do servidor web ao Waitress.

| Variável | Uso |
| --- | --- |
| `ATAC_DATABASE_URL` | URL de conexão com o PostgreSQL |
| `ATAC_SECRET_KEY` | Segredo privado e persistente usado nas sessões |
| `ATAC_HTTPS` | Defina como `1` quando o acesso público usar HTTPS |
| `ATAC_HOST` | Endereço de escuta. O padrão é `127.0.0.1` |
| `ATAC_PORT` | Porta de escuta. O padrão é `8000` |
| `ATAC_PRINTER` | Nome da fila de impressão no computador do servidor ou `PDF` para sempre baixar o arquivo. No Windows, sem configuração, usa a única impressora física disponível ou a física padrão. No Linux, usa o comando `lp`. |
| `ATAC_TIMEZONE` | Fuso usado pela aplicação. O padrão é `America/Belem` |

Inicialize o banco e cadastre o administrador real com os comandos abaixo. A criação de usuário solicita a senha no terminal.

```powershell
.\.venv\Scripts\python.exe -m flask --app app init-db
.\.venv\Scripts\python.exe -m flask --app app criar-usuario administracao "Administração" --perfil admin
.\.venv\Scripts\python.exe app.py
```

Cadastre a empresa na interface. Depois, crie cada operador indicando o nome fantasia da empresa. Repita a opção `--empresa` para vincular o mesmo operador a outras empresas.

```powershell
.\.venv\Scripts\python.exe -m flask --app app criar-usuario bilheteria "Equipe de bilheteria" --perfil operador --empresa "ATAC"
```
