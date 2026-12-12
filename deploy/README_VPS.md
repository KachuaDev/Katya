# Катя 3.0 — сервер на бесплатном VPS (Oracle Cloud Always Free)

Цель: `server.py` работает на постоянном сервере, а не на домашнем ПК. Публичный
адрес вида `https://130.61.1.2.sslip.io` не меняется, HTTPS-сертификат Caddy
получает автоматически. `server_url.txt` в репозитории указывает на этот адрес,
поэтому клиентам не нужен новый `.exe`.

## 1. Регистрация Oracle Cloud

1. Открой https://www.oracle.com/cloud/free/ и зарегистрируйся (Always Free).
2. Нужна банковская карта для верификации (списывают и возвращают небольшую сумму)
   и телефон. Без карты Oracle аккаунт не выдаёт.
3. Выбери домашний регион поближе (например, Frankfurt или Amsterdam).

## 2. Создание виртуальной машины

Compute → Instances → **Create instance**:

- **Image**: Ubuntu 24.04 (Canonical Ubuntu).
- **Shape**: `VM.Standard.E2.1.Micro` (AMD, 1 ГБ RAM) — доступнее всего,
  либо `VM.Standard.A1.Flex` (Ampere ARM, 1 OCPU / 6 ГБ) — если есть ёмкость.
  1 ГБ RAM достаточно для FastAPI + GigaChat-прокси.
- **Networking**: создать/выбрать VCN с публичной подсетью,
  **Assign a public IPv4 address** — включено.
- **SSH keys**: *Generate a key pair for me* → скачать приватный ключ
  (`ssh-key-....key`). Он понадобится для входа.
- Записать **Public IP address** инстанса.

## 3. Открыть порты 80 и 443

Oracle блокирует трафик на двух уровнях.

**В консоли Oracle:** Networking → Virtual Cloud Networks → твоя VCN →
Security Lists → Default Security List → **Add Ingress Rules**:

| Stateless | Source    | IP Protocol | Destination Port Range |
|-----------|-----------|-------------|------------------------|
| No        | 0.0.0.0/0 | TCP         | 80                     |
| No        | 0.0.0.0/0 | TCP         | 443                    |

**На самой VM** это сделает `install.sh` (iptables), отдельно ничего не нужно.

## 4. Подключение с Windows

В PowerShell (ключ лежит, например, в `Downloads`):

```powershell
ssh -i "$env:USERPROFILE\Downloads\ssh-key-2026-12-12.key" ubuntu@<PUBLIC_IP>
```

Первый раз подтверди fingerprint (`yes`). Если PowerShell ругается на права ключа —
скопируй ключ в `C:\Users\ХАКЕР338\.ssh\katya.key` и выполни:

```powershell
icacls "$env:USERPROFILE\.ssh\katya.key" /inheritance:r /grant:r "$env:USERNAME:R"
```

## 5. Копирование файлов на сервер

Из папки проекта на Windows:

```powershell
$IP = "<PUBLIC_IP>"
$KEY = "$env:USERPROFILE\.ssh\katya.key"
scp -i $KEY -r deploy ubuntu@${IP}:/home/ubuntu/katya-deploy
scp -i $KEY server.py ubuntu@${IP}:/home/ubuntu/katya-deploy/
scp -i $KEY .env ubuntu@${IP}:/home/ubuntu/katya-deploy/
```

> `.env` содержит `GIGACHAT_CREDENTIALS`. Он уедет только на твой сервер.

## 6. Установка

На сервере (домен = публичный IP + `.sslip.io`, DNS уже работает):

```bash
cd /home/ubuntu/katya-deploy
sudo bash install.sh <PUBLIC_IP>.sslip.io
```

Скрипт поставит Python, Caddy, создаст пользователя `katya`, поднимет
systemd-сервис `katya` на `127.0.0.1:8000` и настроит HTTPS.

Проверка:

```bash
curl http://127.0.0.1:8000/
curl https://<PUBLIC_IP>.sslip.io/
```

Оба должны вернуть `{"status":"ok","service":"katya-proxy"}`.

## 7. Переключить клиентов на новый адрес

В `server_url.txt` записать:

```
https://<PUBLIC_IP>.sslip.io
```

Затем:

```bash
git add server_url.txt
git commit -m "Point clients to stable VPS"
git push
```

Клиенты читают `server_url.txt` с GitHub при старте, поэтому новый `.exe`
собирать не нужно. Старые запущенные копии подхватят адрес после перезапуска.

## 8. Обслуживание

```bash
sudo systemctl status katya      # состояние сервера
sudo systemctl restart katya     # перезапуск
sudo journalctl -u katya -f      # логи
sudo systemctl status caddy      # HTTPS
```

Файл активаций: `/opt/katya/activated_keys.json` — делай резервные копии:

```bash
sudo cp /opt/katya/activated_keys.json /home/ubuntu/activated_keys-$(date +%F).json
```

Смени админский ключ в `/opt/katya/.env`:

```
ADMIN_PANEL_KEY=придумай-длинный-ключ
```

и перезапусти: `sudo systemctl restart katya`.

## Запасной вариант без VPS (используется сейчас)

Если Oracle/ngrok недоступны из региона, сервер работает на домашнем ПК через
**localtunnel** — бесплатно, без регистрации и без карты, с постоянным
поддоменом:

```
https://katya-kachua-2026.loca.lt
```

Как это устроено:

- `server.py` слушает только `127.0.0.1:8000` (наружу не открыт);
- `node lt.js --port 8000 --subdomain katya-kachua-2026` даёт постоянный
  HTTPS-адрес;
- сторожевой скрипт `C:\Users\ХАКЕР338\AppData\Local\KatyaProxy\watchdog.ps1`
  каждые 20 секунд проверяет оба процесса и перезапускает упавшие;
- задача Планировщика Windows **Katya Server** запускает сторож при входе.

Минусы: ПК должен быть включён и в сети; поддомен `loca.lt` не зарезервирован
юридически — при долгом простое его может занять другой пользователь. Для
коммерческого масштаба лучше VPS из основной инструкции.

ngrok в РФ не подходит: регистрация блокируется по IP (`ERR_NGROK_1230`).
