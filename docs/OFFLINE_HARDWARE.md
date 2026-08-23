# Controle offline por UART

## Módulo identificado

- Modelo: `CTTG-40X24-WIFI-AKS2`
- Código impresso: `112222062000032`
- Fabricação: `2024-05-28`
- Homologação Anatel: `15761-23-12547`
- Formato: dongle com conector USB-A, usado como interface física pela
  evaporadora AUX/Elgin.

## Conclusão

O firmware original deste módulo não respondeu a discovery, autenticação nem
consulta Broadlink LAN. Há confirmação independente de que um ar-condicionado
AUX fornecido com exatamente o módulo `CTTG-40X24-WIFI-AKS2` funciona com um
ESP32 DevKit V1 e o componente `esphome_aux_ac_component`, usando UART 4800
baud, 8 bits, paridade par e 1 stop bit (8E1).

Essa substituição preserva leitura e controle bidirecionais e remove a
dependência da AUX Cloud.

## Pinagem provável para a revisão pós-julho de 2022

O módulo foi fabricado em 2024, portanto deve usar a revisão nova documentada:

| Pino USB físico | Uso no ar-condicionado |
|---|---|
| 1 | Alimentação, observada entre aproximadamente 8,5 e 14 V conforme revisão |
| 2 | TX do ar-condicionado; conectar ao RX do ESP através de conversão para 3,3 V |
| 3 | RX do ar-condicionado; conectar ao TX do ESP |
| 4 | GND comum |

Esta pinagem deve ser confirmada com multímetro antes de energizar qualquer
protótipo.

## Hardware de referência

- ESP32 DevKit V1 / ESP32-WROOM-32;
- conversor buck adequado, por exemplo LM2596, regulado para 5,0 V no `VIN`;
- divisor resistivo ou level shifter no sinal AC TX → ESP RX;
- conector USB-A macho/breakout dedicado ao protótipo;
- caixa isolante.

Configuração validada publicamente para o mesmo dongle:

```yaml
uart:
  tx_pin: GPIO17
  rx_pin: GPIO16
  baud_rate: 4800
  data_bits: 8
  parity: EVEN
  stop_bits: 1

logger:
  baud_rate: 0
```

## Aviso de segurança

O conector somente tem formato USB. Ele pode apresentar tensão muito superior
aos 5 V de uma porta USB comum e transporta UART nos pinos de dados.

**Nunca conecte esse dongle, a porta da evaporadora ou o protótipo diretamente
a um computador, carregador USB, pendrive ou adaptador USB serial.**

Desenergize o ar-condicionado no disjuntor antes de inserir, remover ou medir o
conector. A etapa de montagem deve ser feita apenas após confirmar tensão,
polaridade e direção de TX/RX.

## Fontes

- Componente ESPHome AUX: https://github.com/GrKoR/esphome_aux_ac_component
- Hardware e revisões de pinagem: https://github.com/GrKoR/esphome_aux_ac_component/blob/master/docs/HARDWARE-EN.md
- Caso confirmado com o mesmo módulo: https://github.com/GrKoR/esphome_aux_ac_component/issues/219
