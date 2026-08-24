# Protocol research log

| Teste | Pacote/ação | Resultado | Conclusão | Próximo teste |
|---|---|---|---|---|
| Presença IP | ICMP echo | Resposta recebida | Host presente | Identificar serviços |
| Identidade LAN | ARP | `e8:70:72:83:2b:4e` | MAC disponível sem hardcode | Consultar firmware/modelo |
| Discovery direto | Broadlink hello UDP/80 | Timeout | Inconclusivo para LAN em geral | Testar portas variantes |
| Discovery broadcast | Broadlink UDP/80 | Zero respostas | Broadcast clássico não respondeu | Portas 15001 e 2415 |
| Autenticação | Broadlink AUTH `0x65` UDP/80 | Timeout | AUTH clássico não exposto | AUX Cloud ou captura controlada |
| Rejeição UDP | Discovery direcionado no Windows | `WinError 10054` observado | Ao menos uma porta devolveu ICMP unreachable; executar CLI corrigida para identificar qual | Testar 80, 15001 e 2415 separadamente |
| Portas AUX | Discovery direcionado UDP/15001 e UDP/2415 | ICMP unreachable em ambas | Portas variantes fechadas/rejeitadas | Testar conta AUX Cloud |
| Serviços TCP | Connect em 80, 443, 8080, 8888, 6666 e 6668 | Nenhuma porta aberta | Sem API TCP local evidente | Testar conta AUX Cloud |
| AUX Cloud EUA | Login criptografado com usuário legado `8153` | Status `-1005`, dados inválidos | API alcançável; identificador numérico não foi aceito | Associar e usar e-mail no AC Freedom |
| AUX Cloud EUA | Login com e-mail associado | Login aceito; `Ar Suite Master` encontrado | Conta, região e dispositivo confirmados | Consultar estado |
| Estado cloud | `DNA.KeyValueControl`, ação `get` | Desligado, 22 °C, frio | Leitura cloud funcional e reproduzível | Mapear funções adicionais |
| Energia cloud | `DNA.KeyValueControl`, ação `set`, parâmetro `pwr` | Aparelho ligou e confirmou estado na releitura | Escrita cloud funcional com proteção por seleção de dispositivo | Manter confirmação pós-comando |
| Segundo módulo | ICMP/ARP em `192.168.68.51` | Online, MAC `e8:70:72:83:ea:66` | Mesmo fabricante/família do primeiro | Verificar vínculo cloud |
| Segundo módulo LAN | Discovery/AUTH nas portas 80, 15001 e 2415 | Mesmo padrão de timeout/rejeição | LAN clássica indisponível | Associar ou compartilhar via cloud |
| Segundo módulo cloud | Dispositivos próprios e `shareFromOther` | Não listado | Conta atual não possui sessão autorizada para ele | Associar/compartilhar no app |
| Funções auxiliares cloud | Parâmetros `scrdisp`, `ac_slp`, `ecomode`, `ac_health`, `mldprf` | Presentes no estado AUX e usados por integrações independentes | Display, sono, eco, ionizador e antimofo podem usar escrita com releitura de confirmação | Validar cada função no modelo Elgin |
| Timer cloud | Busca em clientes AUX Cloud abertos | Nenhum parâmetro/endpoint confiável encontrado | Não enviar comandos cloud desconhecidos; agendar no servidor por enquanto | Capturar tráfego do timer oficial ou usar protocolo local documentado |
