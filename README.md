# AI 英語面試練習系統

幫助大學生練習英文面試的 AI 輔助平台。學生依序完成「欲應徵的職位 → 寫作練習 → 跟讀練習 → 角色扮演 → AI 回饋 → 心得撰寫」六個區段，老師（管理員）負責開放作業與正式批改。

本專案以 [Apache License 2.0](LICENSE) 開放原始碼。部署者需自行準備外部服務帳號，並負責學生資料告知、同意、保存、刪除及跨境傳輸等適用規範。本專案不附帶任何真實學生資料或可直接使用的服務憑證。

---

## 學生操作流程

| 區段 | 內容 |
|------|------|
| 1. 欲應徵的職位 | 設定目標職位、工作內容與所需職能，系統據此產生每題的個人化學習鷹架 |
| 2. 寫作練習 | 寫草稿 → 取得 AI 練習回饋 → 修改為最終稿 |
| 3. 跟讀練習 | 系統將最終稿轉成示範語音，學生跟讀並錄音上傳 |
| 4. 角色扮演 | AI 面試官提問 4 題核心題目，再加 1 題未預告的臨場追問 |
| 5. AI 回饋 | 整理整場面試的優勢與改進建議，不列入正式成績 |
| 6. 心得撰寫 | 對照作答與 AI 回饋完成反思，送出後由老師正式批改 |

每份作業最多可練習 3 次。

---

## 系統架構

```
瀏覽器（HTML／JavaScript，Bootstrap 5）
        │
FastAPI（gunicorn + uvicorn，容器內 port 7682）
  ├── /api/auth/*      登入與帳號
  ├── /api/student/*   學生功能
  ├── /api/admin/*     管理員功能
  └── /static/*        前端頁面
        │
        ├── PostgreSQL 15（僅容器內部存取）
        ├── S3 相容物件儲存（錄音、照片、成果包）
        ├── OpenAI（文字回饋、Whisper 語音辨識）
        ├── Google Cloud Text-to-Speech（語音合成）
        └── SMTP（帳號、提醒與成果通知信）
```

### 外部服務

以下帳號需由部署者自行申請，其中 OpenAI 與 Google Cloud 依用量計費。正式環境全部都要；本機試用可以先只填需要的項目。

| 項目 | 用途 | 沒有設定時 |
|------|------|------|
| OpenAI API | AI 回饋、角色扮演、語音辨識（Whisper） | 沒有 AI 回饋與語音辨識，學生無法完成練習 |
| Google Cloud Text-to-Speech | 語音合成（Chirp 3 HD），需啟用計費並建立 API key | 跟讀與角色扮演沒有語音 |
| S3 相容物件儲存 | 儲存學生錄音、心得照片與成果包（範例使用 Oracle Object Storage） | 無法上傳錄音、寄送成果 |
| SMTP 信箱 | 寄送帳號啟用連結、密碼重設、截止提醒與成果通知 | 學生收不到啟用連結，需[手動產生](#手動產生帳號啟用連結) |
| Cloudflare Turnstile | 登入頁防機器人驗證 | 本機可留空；正式環境必填，缺少時服務不會啟動 |
| 網域與 HTTPS 反向代理 | 正式環境對外服務 | 正式環境無法登入 |

上述供應商只是目前的部署範例，不是 Apache-2.0 授權的一部分，也不代表只能使用這些供應商。

---

## 本機試用與開發

只想先看看系統，或要修改程式時使用。需要 Docker Engine 與 Compose plugin（或 Docker Desktop）、Git，以及用來產生亂數的 Python 3。

### 1. 下載並設定

```bash
git clone https://github.com/teaching-practice-lab-oral/oral.git
cd oral
cp .env.example .env
python3 -c "import secrets; print(secrets.token_hex(32))"   # 產生亂數，貼到下表的 SECRET_KEY
```

用文字編輯器打開 `.env`，修改以下項目：

| 設定 | 本機的值 |
|------|------|
| `SECRET_KEY` | 剛才產生的亂數 |
| `POSTGRES_PASSWORD` | 自訂的資料庫密碼，建議只用英文與數字 |
| `DATABASE_URL` | `postgresql://meet:同一組密碼@db:5432/meetdb` |
| `APP_ENV` | `development` |
| `PUBLIC_BASE_URL`、`CORS_ORIGINS` | `http://localhost:7683` |
| `TRUSTED_HOSTS` | `localhost,127.0.0.1` |
| `TURNSTILE_SECRET_KEY`、`TURNSTILE_SITE_KEY` | **清空**。留著範例值會讓登入按鈕一直無法按 |
| `OPENAI_API_KEY`、`GOOGLE_TTS_API_KEY`、`OCI_*`、`MAIL_*` | 有申請就填真實的值，沒有就清空 |
| `OBJECT_STORAGE_NAMESPACE` | 有設定物件儲存時必填，例如 `oral-local-test` |

### 2. 啟動

```bash
docker compose up -d --build
docker compose ps -a
```

第一次建置約需幾分鐘。正常狀態是 `db` 與 `web` 為 `Up`，`migrate` 為 `Exited (0)`。

### 3. 建立管理員並登入

```bash
docker compose exec web python scripts/init_admin.py \
  --name "系統管理員" --student-id admin001 --email admin@example.com
```

依提示輸入兩次密碼，再到 `http://localhost:7683/login` 以 `admin001` 登入。接下來的操作請看[開始使用](#開始使用)。

### 注意事項

- 本機版只能從執行 Docker 的那台電腦開啟。
- `app/`、`alembic/` 與 `scripts/` 會掛載進容器，修改程式後執行 `docker compose restart web` 即可。
- 修改 `.env` 後要執行 `docker compose up -d`；`restart` 不會讀取新的設定。
- 想清空本機資料重新開始，執行 `docker compose down -v`。這會刪除本機資料庫。
- 請勿使用真實學生資料，也不要把 `.env`、資料庫備份、匯出檔、錄音或照片提交到版本控制。

---

## 正式環境部署

以下以 Ubuntu 伺服器（範例為 OCI Ampere A1 ARM VM）為例，x86 主機步驟相同。開始前請準備：

- 一台可用 SSH 登入的伺服器
- 一個網域，並已將 DNS 指向伺服器（使用 Cloudflare Tunnel 則由 Tunnel 設定）
- [外部服務](#外部服務)表列的帳號與金鑰

### 1. 安裝 Docker

依 [Docker 官方文件](https://docs.docker.com/engine/install/ubuntu/) 安裝 Docker Engine 與 Compose plugin，然後讓目前使用者不需要 `sudo`：

```bash
sudo usermod -aG docker $USER   # 重新登入後生效
docker run hello-world          # 看到 Hello from Docker! 代表安裝成功
```

### 2. 下載專案，改成貴校的資料

```bash
git clone https://github.com/teaching-practice-lab-oral/oral.git
cd oral
```

**建置前必須修改法律文件。** 以下頁面寫的是原開發團隊（國立雲林科技大學）的單位、負責人、信箱、電話與研究計畫，直接上線等於向學生告知錯誤的個資負責人：

| 檔案 | 內容 |
|------|------|
| `app/legal/privacy-notice.html` | 隱私權政策 |
| `app/legal/system-terms.html` | 使用者條款 |
| `app/legal/index.html` | 法律文件首頁 |

請依貴校的蒐集目的、保存期限與使用的外部服務逐段檢視，不要只替換名稱；內容請由貴校個資或法務單位確認。

學生第一次登入時必須同意這兩份文件。日後若再修改內容，請同時更新頁面上的版本與 `app/services/legal_acknowledgement.py` 中的 `version`，系統才會要求所有學生重新同意。

### 3. 準備物件儲存

以 Oracle Object Storage 為例：

1. OCI Console → Object Storage → **Create Bucket**，Visibility 選 **Private**。
2. Identity → Users → 你的帳號 → **Customer Secret Keys** → **Generate Secret Key**，記下 Access Key ID 與 Secret Access Key（Secret 只顯示一次）。
3. S3 端點格式為 `https://<namespace>.compat.objectstorage.<region>.oraclecloud.com`，namespace 可在 Object Storage 頁面看到。

### 4. 設定 Cloudflare Turnstile

Cloudflare Dashboard → Turnstile → **Add Site**，填入網域，記下 Site Key 與 Secret Key。網域不必由 Cloudflare 代管。

### 5. 設定環境變數

```bash
cp .env.example .env.production
nano .env.production
```

逐項填寫，不要留下範例假值。系統啟動時只會檢查部分必要設定，**範例假值不一定會報錯**，而是到使用時才失敗，請逐項確認：

| 設定 | 說明 |
|------|------|
| `POSTGRES_PASSWORD`、`DATABASE_URL` | 使用長亂數密碼，建議只用英文與數字；兩處的帳號、密碼與資料庫名稱必須一致。**資料庫建立後再改 `POSTGRES_PASSWORD` 不會生效** |
| `SECRET_KEY` | `python3 -c "import secrets; print(secrets.token_hex(32))"` |
| `OBJECT_STORAGE_NAMESPACE` | 8–64 字元，例如 `python3 -c "import secrets; print('oral-' + secrets.token_hex(12))"`。**每次重建資料庫都要換新值**，避免新資料覆寫物件儲存中的舊媒體 |
| `PUBLIC_BASE_URL` | 對外的 HTTPS 網址，寄給學生的連結會使用這個網址 |
| `CORS_ORIGINS`、`TRUSTED_HOSTS` | 明確列出正式網域，不可使用 `*`。`CORS_ORIGINS` 要包含 `https://`，`TRUSTED_HOSTS` 不要 |
| `TRUSTED_PROXY_IPS` | 反向代理的來源位址。代理和網站在同一台主機時沿用範例值；設錯會讓所有使用者被視為同一個 IP，登入失敗次數合併計算 |
| `TURNSTILE_SECRET_KEY`、`TURNSTILE_SITE_KEY` | 第 4 步取得的金鑰 |
| `PROTECTED_ADMIN_STUDENT_ID` | 指定管理員的帳號，要和第 8 步建立的帳號一致。只有此帳號能修改評分規準、建立預設作業與其他管理員、解除全站登入限制等 |
| `OPENAI_API_KEY`、`GOOGLE_TTS_API_KEY`、`OCI_*`、`MAIL_*` | 外部服務憑證；`MAIL_PASSWORD` 請填 SMTP 服務商核發的密碼 |
| `MAIL_REPLY_TO`、`PASSWORD_RESET_ADMIN_EMAIL` | 老師或管理員的信箱。學生申請重設密碼時，系統會另外通知後者 |

其餘項目（API 用量與上傳／匯出限流、資料保留天數、併發數）可沿用 [.env.example](.env.example) 的預設值。

### 6. 建置並啟動

```bash
docker build --pull --no-cache -t oral:latest .
docker compose --env-file .env.production -f docker-compose-production.yml up -d
docker compose --env-file .env.production -f docker-compose-production.yml ps -a
```

映像檔直接在伺服器上建置，只存在本機。正式環境的 Compose 固定使用本機的 `oral:latest`，沒有先建置就啟動會出現 `No such image: oral:latest`。`app/` 的內容（包含法律文件）會打包進映像檔，之後修改都要重新建置。

啟動順序為：`db` → `migrate`（套用資料庫遷移、建立系統評分規準、執行 `alembic check`，完成後退出）→ `web`。正常狀態是 `db`、`web`、`pg_backup` 為 `Up`，`migrate` 為 `Exited (0)`。

資料庫遷移從 `001_current_schema_baseline` 開始，早於此 baseline 的舊資料庫不支援直接升級，需先備份再重建。

### 7. 設定 HTTPS 反向代理

`web` 在主機的 7682 port 提供 HTTP 服務，**必須透過 HTTPS 網域使用**：用 IP 連線會被拒絕（400），用 HTTP 則無法維持登入。以下擇一：

- **Caddy**（自動申請憑證）：依[官方文件](https://caddyserver.com/docs/install)安裝在主機上，將 `/etc/caddy/Caddyfile` 改為下列內容，再執行 `sudo systemctl reload caddy`。防火牆需開放 80 與 443。

  ```
  你的網域.com {
      reverse_proxy 127.0.0.1:7682
  }
  ```

- **Cloudflare Tunnel**：將網域的服務指向 `http://localhost:7682`，不需開放任何 port。
- **Nginx 等其他代理**：轉送到 `127.0.0.1:7682`，並保留 `Host`、設定 `X-Real-IP`；上傳上限至少設為 56 MB（Nginx 為 `client_max_body_size 56m;`）。

7682 不需要對外開放，請不要在雲端防火牆（例如 OCI Security List）放行。Docker 開放的 port 不受 `ufw` 規則限制。

用瀏覽器開啟 `https://你的網域.com/login`，看到登入頁即可繼續。

### 8. 建立第一個管理員帳號

```bash
docker compose --env-file .env.production -f docker-compose-production.yml exec web \
  python scripts/init_admin.py --name "系統管理員" --student-id admin001 --email admin@example.com
```

指令會要求輸入並確認密碼，輸入內容不會顯示，也不會留在 shell history。完成後到 `<PUBLIC_BASE_URL>/login` 登入。

`--student-id` 必須與 `PROTECTED_ADMIN_STUDENT_ID` 相同，否則登入後看不到「建立預設五套作業」等功能。

接下來的操作請看[開始使用](#開始使用)。

### 更新版本

在伺服器上更新程式碼、重新建置，再重啟服務：

```bash
git pull
docker tag oral:latest oral:previous   # 保留上一版，需要時可退回
docker build --pull --no-cache -t oral:latest .
docker compose --env-file .env.production -f docker-compose-production.yml up -d
```

`migrate` 會在 `web` 啟動前自動套用新的資料庫遷移。更新前建議先[手動備份](#備份與還原)。如果 `git pull` 因為改過的法律文件而衝突，請保留貴校的版本。

新版有問題時退回上一版。如果新版已套用新的資料庫遷移，舊版會無法啟動，必須同時還原更新前的備份：

```bash
docker tag oral:previous oral:latest
docker compose --env-file .env.production -f docker-compose-production.yml up -d web
```

---

## 開始使用

以指定管理員登入後：

1. **建立作業**：「作業」頁 →「建立預設五套作業」，或自行「新增作業」。預設作業建立後是**關閉**的，請逐一按「編輯」設定開放與截止日期，再按「啟用」。
2. **新增學生**：「使用者」頁可逐筆新增或以 Excel 匯入。Excel 第一列為標題，欄位依序為：學號、姓名、電子郵件、課號（選填）、備用信箱（選填）。
3. **學生啟用帳號**：單筆新增時，系統會自動寄出設定密碼的連結；Excel 匯入後，依畫面提示寄送。連結預設 7 天內有效，可在使用者列表補寄。
4. **試做一次**：正式開課前，請用測試學生帳號走完六個區段，確認 AI 回饋、語音、錄音和寄信都正常。錄音時瀏覽器需允許使用麥克風。
5. **批改與寄送成果**：學生送出心得後，在「批改」頁評分，再到「作業」頁按「寄送作業成果」。

### 手動產生帳號啟用連結

沒有設定 SMTP，或學生收不到信時，可以在伺服器上產生連結，再交給本人。把 `S001` 換成該帳號的學號：

```bash
docker compose exec -T web python - S001 <<'PY'
import sys
from app.database import SessionLocal
from app.models import User
from app.services.password_links import issue_password_link, link_purpose_for

with SessionLocal() as db:
    user = db.query(User).filter_by(student_id=sys.argv[1]).one()
    url, expires_at = issue_password_link(db, user, purpose=link_purpose_for(user))
    db.commit()
    print(url, "有效至", expires_at)
PY
```

正式環境請將開頭的 `docker compose` 改為 `docker compose --env-file .env.production -f docker-compose-production.yml`。拿到連結的人就能設定該帳號的密碼，且先前寄出的連結會失效。

---

## 維運

### 常用指令

以下指令都需要加上 `--env-file .env.production -f docker-compose-production.yml`，為簡潔起見以 `$PROD` 表示：

```bash
PROD="--env-file .env.production -f docker-compose-production.yml"

docker compose $PROD logs -f web          # 查看網站 log
docker compose $PROD logs migrate         # 查看資料庫遷移 log
docker compose $PROD restart web          # 重新啟動網站
docker compose $PROD run --rm migrate     # 手動重跑遷移與系統資料檢查（可重複執行）
docker compose $PROD exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'   # 進入資料庫
```

### 備份與還原

`pg_backup` 每天 03:00（台灣時間）將資料庫備份到 `./pg_backup/`，保留 7 天。備份不含物件儲存中的錄音與照片，也只存在同一台主機，請定期複製到其他地方。備份含學生個資，請限制存取。

```bash
# 立即備份（檔案只有自己能讀）
(umask 077; docker compose $PROD exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > manual_$(date +%Y%m%d_%H%M%S).dump)

# 還原（會覆蓋現有資料，請先備份）
docker compose $PROD stop web
docker compose $PROD exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner --single-transaction' < 備份檔.dump
docker compose $PROD up -d
```

`pg_backup/` 內的檔案屬於 root，讀取時需要 `sudo`，例如 `sudo cat pg_backup/檔名.dump | docker compose $PROD exec ...`。

### 解除登入鎖定

同一帳號連續登入失敗 5 次會鎖定 15 分鐘；同一來源 IP 在 15 分鐘內失敗次數過多也會被暫時限制。

指定管理員可在「稽核」→「登入稽核」分頁按「一鍵解除登入限制」，會清除所有帳號的鎖定與來源 IP 的失敗計數；登入紀錄不會刪除，操作會記在「敏感操作」分頁。

### API 用量限制

| 設定 | `.env.example` 的值 | 說明 |
|------|------|------|
| `STAGE_HOURLY_LIMIT` | 20 | 每個階段每小時的 AI 呼叫次數 |
| `DAILY_API_LIMIT` | 40 | 每位學生每天的外部 API 呼叫次數（未設定時為 50） |
| `MAX_AUDIO_SECONDS` | 300 | 單一錄音的最長秒數 |

若需手動清除某位學生當天的 API 用量：

```bash
docker compose $PROD exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
DELETE FROM api_usage_logs
WHERE user_id = <學生的 user_id>
  AND called_at >= (NOW() AT TIME ZONE 'Asia/Taipei')::date;
SQL
```

---

## 常見問題

**`migrate` 出現 `password authentication failed`？**
資料庫的密碼在第一次啟動時就固定了，之後改 `.env` 不會改到它。請改回原本的密碼；如果是還沒有資料的新環境，可執行 `docker compose $PROD down -v` 清空資料庫後重新啟動。**`-v` 會刪除所有資料。**

**`migrate` 或 `web` 沒有啟動？**
執行 `docker compose $PROD logs migrate` 查看原因。常見的是缺少必要設定、`DATABASE_URL` 與 `POSTGRES_*` 不一致，或 `OBJECT_STORAGE_NAMESPACE` 格式不符。

**登入按鈕一直不能按？**
Turnstile 沒有通過驗證。請確認 Site Key 正確，且 Turnstile 設定的網域包含目前的網域；本機環境請將兩個 `TURNSTILE_*` 清空。

**改了設定檔卻沒有效果？**
請執行 `up -d` 重新建立容器；`restart` 不會讀取新的環境變數。

**網站顯示 `Invalid host header` 或 400？**
瀏覽器使用的網域沒有列在 `TRUSTED_HOSTS`，或是直接用 IP 連線。

**網站打不開？**
先在伺服器執行 `curl -s -o /dev/null -w "%{http_code}\n" -H "Host: 你的網域.com" http://127.0.0.1:7682/login`。看到 `200` 表示系統正常，問題在反向代理、DNS 或防火牆；沒有回應則查看 `docker compose $PROD logs web`。

**看不到「建立預設五套作業」？**
目前登入的帳號不是 `PROTECTED_ADMIN_STUDENT_ID`。修改後執行 `up -d`。

**稽核紀錄裡所有人的 IP 都是 `172.x.x.x`？**
系統沒有認得反向代理，請檢查 `TRUSTED_PROXY_IPS`，並確認代理有傳送 `X-Real-IP` 或 `X-Forwarded-For`。

---

## 授權

除非檔案另有明確標示，本 repository 的原始碼與文件依 Apache License 2.0 提供。第三方依賴、遠端載入資產、基底映像與外部服務仍適用各自條款。
