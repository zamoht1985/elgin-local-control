# Controle da Casa

Controle responsivo para aparelhos Elgin/AUX e Samsung SmartThings, com descoberta
de múltiplos dispositivos, comandos cloud confirmados, timers e histórico. O projeto continua
com uma trilha de diagnóstico LAN para viabilizar controle totalmente offline.

## Instalação no Windows

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
```

## Diagnóstico do aparelho

O MAC pode ser omitido: a ferramenta tenta aprendê-lo via ARP.

```powershell
.\.venv\Scripts\python.exe -m elgin_control diagnose 192.168.68.52
```

Saída JSON:

```powershell
.\.venv\Scripts\python.exe -m elgin_control diagnose 192.168.68.52 --json
```

## API local

```powershell
.\.venv\Scripts\python.exe -m elgin_control serve
```

Abra `http://localhost:8000/docs`. O acesso por outro dispositivo usa o IP do
computador, por exemplo `http://192.168.68.73:8000/docs`, se o Firewall do
Windows permitir. Nenhuma porta é aberta automaticamente no firewall.

O diagnóstico de rede pela API aceita apenas endereços IPv4 privados listados
em `ELGIN_DIAGNOSTIC_TARGETS`, separados por vírgulas. Defina a lista no servidor
local para habilitar essa rota. O comando de diagnóstico no terminal continua
disponível diretamente no computador que está na rede do aparelho.

## Testes

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Não existem testes de escrita em hardware na suíte padrão.

## Descoberta AUX Cloud (somente leitura)

Preencha `.env` e execute:

```powershell
.\.venv\Scripts\python.exe -m elgin_control cloud-discover
```

O comando faz login e lista famílias/dispositivos, mas não altera o aparelho.

## API publicada

Todos os endpoints operacionais exigem um bearer token configurado em
`ELGIN_API_TOKEN`. O único endpoint público é `/api/health`.

```text
Authorization: Bearer <ELGIN_API_TOKEN>
```

O arquivo `render.yaml` prepara uma instância gratuita no Render. As
credenciais AUX e o token devem ser cadastrados como secrets no painel; nunca
devem ser enviados ao repositório.

Para ler o estado operacional real:

```powershell
.\.venv\Scripts\python.exe -m elgin_control cloud-state
```

A interface web lista todos os dispositivos próprios e compartilhados da conta,
com nome, energia e temperatura configurada. Cada comando inclui o `endpoint_id`
do cartão selecionado, evitando ambiguidade quando houver mais de um aparelho.

Depois de selecionar um aparelho, a interface permite:

- ligar/desligar e ajustar temperatura, modo e ventilação;
- alternar funções que o Elgin informa ao painel, como display, sono, econômico,
  ionizador, antimofo, autolimpeza, oscilação e aquecimento auxiliar;
- criar/cancelar timers de energia de 1 minuto a 24 horas;
- consultar o histórico de comandos e mudanças observadas nas leituras.

Timers e histórico usam SQLite em `ELGIN_DATA_PATH` (padrão
`data/elgin-control.db`). Isso é persistente no notebook-servidor. No Render
gratuito, o disco é efêmero e o serviço pode adormecer, portanto os timers devem
ser considerados apenas experimentais até a migração para o servidor local.

Timers atrasados mais de cinco minutos são registrados como falha. Se a
execução for interrompida após o início do envio, o painel registra que é
preciso conferir o estado do aparelho antes de repetir o comando.

## Samsung SmartThings

O conector SmartThings lista automaticamente os ares-condicionados Samsung da
conta e oferece energia, temperatura, modo, ventilação, timer e histórico. Para
uma validação inicial, configure `SMARTTHINGS_TOKEN` no `.env` local ou em
**Environment** no Render.

Modos, ventilação e oscilação são apresentados conforme o que o SmartThings
reporta para cada aparelho. Modelos que informam uma temperatura de aquecimento
separada recebem um ajuste próprio.

Para acesso continuo, configure a integracao OAuth no Render:

```text
SMARTTHINGS_CLIENT_ID=<clientId do OAuth-In App>
SMARTTHINGS_CLIENT_SECRET=<clientSecret do OAuth-In App>
SMARTTHINGS_REDIRECT_URI=https://elgin-local-control.onrender.com/api/smartthings/oauth/callback
SMARTTHINGS_TOKEN_ENCRYPTION_KEY=<segredo aleatorio longo>
```

Depois do deploy, entre no site com a senha familiar e abra
`/api/smartthings/oauth/start`. O servidor solicita os escopos
`r:locations:*`, `r:devices:*` e `x:devices:*`, guarda o par de tokens
criptografado e o renova automaticamente. `SMARTTHINGS_TOKEN` permanece como
fallback temporario e pode ser removido depois da conexao OAuth.

O banco configurado em `ELGIN_DATA_PATH` precisa ser persistente. O filesystem
do plano gratuito do Render e efemero; sem disco ou datastore persistente sera
necessario reconectar a conta depois de um redeploy ou reinicializacao que apague
o arquivo.

Tokens pessoais novos do SmartThings expiram em 24 horas e servem somente para
testes. A integração permanente deve migrar para OAuth Service Integration, com
renovação automática do token. Nunca coloque um token no GitHub ou no código.

O identificador interno Samsung recebe o prefixo `smartthings:`. Assim, o mesmo
endpoint da aplicação encaminha cada comando ao provedor correto sem colisões.

Interruptores eWeLink vinculados ao SmartThings aparecem agrupados em **Luzes**.
A página de iluminação oferece interruptores individuais, ações para acender ou
apagar todas, nome personalizado, timers e histórico por dispositivo. Para as
luzes que reportam nível de brilho, o ajuste aparece no menu de configurações
da luz.

Após validar a leitura, um comando de energia exige desativar conscientemente
`READ_ONLY` e acrescentar a confirmação explícita:

```powershell
.\.venv\Scripts\python.exe -m elgin_control cloud-power on --device-id ENDPOINT_ID --confirm-write
```

O comando consulta o estado antes e depois e falha se o valor efetivo não for
confirmado pelo aparelho.

Temperatura, modo e ventilação usam o mesmo mecanismo:

```powershell
.\.venv\Scripts\python.exe -m elgin_control cloud-set --device-id ENDPOINT_ID --temperature 23 --mode cool --fan auto --confirm-write
```
