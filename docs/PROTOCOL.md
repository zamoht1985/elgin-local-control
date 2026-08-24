# Protocol evidence

## Confirmado

- Em 2026-08-23, o host `192.168.68.52` respondeu a ICMP a partir de
  `192.168.68.73`.
- O ARP do Windows associou o host ao MAC `e8:70:72:83:2b:4e`.
- Não houve resposta ao `hello` Broadlink unicast em UDP/80, com timeout de 3 s.
- Não houve resposta ao discovery Broadlink direcionado nem ao broadcast testado.
- Não houve resposta ao AUTH Broadlink clássico em UDP/80 usando o MAC na ordem
  de rede e na ordem inversa, com timeout de 3 s.
- UDP/15001 e UDP/2415 devolveram rejeição (`ICMP unreachable`) ao probe
  direcionado. UDP/80 recebeu o datagrama, mas não respondeu.
- Nenhuma das portas TCP 80, 443, 8080, 8888, 6666 e 6668 aceitou conexão.
- O endpoint AUX Cloud da região EUA respondeu ao fluxo de login, mas rejeitou
  o usuário legado numérico `8153` com status `-1005` (dados inválidos).
- Após associar e configurar o e-mail, o login AUX Cloud EUA foi aceito e
  retornou `Ar Suite Master`, produto `000000000000000000000000c0620000`,
  com o mesmo MAC observado na LAN.
- A consulta cloud de estado foi aceita: aparelho desligado, alvo 22 °C e valor
  bruto de modo `0`; para o produto AC `c062`, esse valor corresponde a frio.
- O primeiro comando cloud de energia foi executado e o aparelho confirmou o
  novo estado na releitura posterior.
- Um segundo módulo do mesmo fabricante foi localizado em `192.168.68.51`, MAC
  `e8:70:72:83:ea:66`; ele não responde ao protocolo LAN clássico e não aparece
  como dispositivo próprio ou compartilhado na conta cloud configurada.
- O dongle foi identificado visualmente como `CTTG-40X24-WIFI-AKS2`, fabricação
  `2024-05-28`, homologação Anatel `15761-23-12547`.
- Existe caso independente confirmado de controle UART bidirecional com ESP32 e
  `esphome_aux_ac_component` em equipamento fornecido com o mesmo modelo de
  dongle.
- O protocolo AUX no barramento interno possui campos de timer, mas a própria
  documentação comunitária ainda marca partes do comportamento como pendentes de
  validação. A API cloud conhecida não expõe esses campos com equivalência
  confirmada.

## Inferido

- O dispositivo está presente na LAN, mas pode bloquear o protocolo Broadlink
  clássico, usar outra variante/porta ou depender da AUX Cloud.
- O comportamento observado é compatível com módulos novos que operam pela nuvem,
  mas isso ainda precisa ser confirmado pela conta do usuário.

## Não confirmado

- O modelo e a versão do módulo Wi-Fi.
- Suporte a leitura ou escrita local.
- Formato de consulta de estado aceito pelo firmware.
- Qual endereço de e-mail está associado à conta legada `8153`.
- Endpoint cloud nativo usado pelo temporizador do aplicativo Elgin Air.

## Fontes

- `python-broadlink` 0.19.0 (MIT), usado para discovery e AUTH clássicos:
  https://github.com/mjg59/python-broadlink
- Documentação do formato clássico:
  https://github.com/mjg59/python-broadlink/blob/master/protocol.md
- Cliente AUX Cloud para Home Assistant e lista de parâmetros conhecidos:
  https://github.com/maeek/ha-aux-cloud
- Protocolo interno AUX, incluindo campos de timer ainda experimentais:
  https://github.com/GrKoR/AUX_HVAC_Protocol
- Manual Elgin Wi-Fi com o fluxo de temporizador no aplicativo oficial:
  https://d2u2qhufg0q9tn.cloudfront.net/assets/arquivos/manual_1d4b2ffe-30ba-4462-ae9d-c8cb5eeddb69_Manual_WIFI__0046_REV06.pdf
