# Ralômetro

Site: `index.html`. Dados: `dados/politicos.json`. Robô: `robo/atualizar.py` (só Python, sem instalar nada).

- O GitHub roda o robô todo dia às 6h17 e grava os dados novos. Para rodar na hora: aba **Actions** > **Atualizar e publicar o Ralômetro** > **Run workflow**.
- Se uma fonte oficial cair, o robô mantém os últimos dados bons daquele grupo.
- Trocou ministro, presidente ou ministro do STF, ou mudou o salário mínimo? Edite `robo/config.json`. O campo `oficial` é o nome completo como aparece na fonte.
- Novos deputados e senadores entram sozinhos pela lista oficial. Até terem gasto publicado, aparecem com a média do cargo, com aviso.
