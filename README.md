# Popp — On-Demand Event & Room Decoration PWA

Popp is a production-structured Progressive Web App (PWA) for on-demand event and room decoration covering Birthdays, Anniversaries, Proposals, Baby Showers, Housewarmings, Festivals, and Corporate Pop-Ups across three strictly separated role-based portals: **Client**, **Event Decorator**, and **Admin**.

## Project Structure

```text
.
├── app.py                     # Flask REST API, strict RBAC, invoice generator, static/PWA serving
├── database.py                # Dual SQLite / PostgreSQL parameterized SQL layer + seed data
├── mailer.py                  # Nodemailer-compatible SMTP mailer + notification_logs + WhatsApp helpers
├── requirements.txt           # Python dependencies
├── .env.example               # Environment template (SMTP, PostgreSQL/SQLite, WhatsApp webhook)
├── templates/
│   └── emails/
│       ├── base_email.html
│       ├── booking_confirmation.html
│       ├── decorator_assigned.html
│       ├── task_dispatched.html
│       ├── status_update.html
│       └── payout_receipt.html
├── api/
│   └── index.py               # Vercel serverless entrypoint
├── vercel.json                # Vercel CDN + API routing config
└── public/                    # Static PWA shell (served directly by Vercel CDN & Flask locally)
    ├── index.html             # Mobile-first Glassmorphism PWA shell
    ├── manifest.json          # Installable PWA manifest
    ├── service-worker.js      # Offline asset caching & fallback routing
    ├── offline.html           # Offline fallback page
    ├── favicon.ico
    └── static/
        ├── styles.css         # Midnight-navy (#12131A), coral (#FF4D6D), gold (#FFB703) theme
        ├── app.js             # Client, Decorator & Admin portals + SW registration
        └── icons/             # App icons (192x192, 512x512, apple-touch-icon, SVG)
```

## 1. Setup & Configuration

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and configure:
   - **Database**: Leave `DATABASE_URL` empty to use local SQLite (`popp.db`), or set a PostgreSQL connection string (`postgresql://...`).
   - **Email (SMTP / Local Log Mode)**:
     - For real SMTP (e.g. Gmail App Password): set `SMTP_MODE=smtp`, `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, `SMTP_USER`, and `SMTP_PASS`.
     - For zero-config local testing: set `SMTP_MODE=log` (or leave `SMTP_USER`/`SMTP_PASS` blank). All styled HTML emails are still generated, logged to console, and stored in `notification_logs` for preview in the Admin Portal.
   - **WhatsApp**: Pre-formatted `https://wa.me/<phone>?text=...` deep-links work out of the box across all 3 portals. Optionally configure `WHATSAPP_WEBHOOK_URL` or `WHATSAPP_API_TOKEN` + `WHATSAPP_PHONE_NUMBER_ID` for automated server-side Cloud API / Twilio triggers.

## 2. Run the Server

```bash
python app.py
```

Or with Waitress (Windows production WSGI):
```bash
waitress-serve --host=0.0.0.0 --port=5000 app:app
```

Open `http://localhost:5000` in your browser (or install as a PWA on Desktop, Android, or iOS).

## 3. Deploy to Vercel

1. Vercel configuration files are included:
   - `vercel.json` (routes all traffic through `api/index.py` and sets PWA headers for `/service-worker.js` and `/manifest.json`)
   - `api/index.py` (Vercel serverless WSGI entrypoint)
2. In your Vercel project settings (**Settings -> Environment Variables**), add:
   - `SECRET_KEY` (a strong random string)
   - `DATABASE_URL` (your PostgreSQL connection URI, e.g. Neon `postgresql://...`)
   - `SMTP_MODE=smtp`, `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, `SMTP_SECURE=tls`, `SMTP_USER`, `SMTP_PASS`, `SMTP_FROM_NAME=Popp Celebrations`, `SMTP_FROM_EMAIL`
   - `APP_BASE_URL=https://your-vercel-domain.vercel.app`
3. Deploy via `vercel --prod` or connect your Git repository in the Vercel dashboard.

## 4. Seeded Demo Accounts (Password: `popp1234`)

- **Client**: `client@popp.in` (Ananya Iyer)
- **Top-Rated Decorator (4.9★)**: `decorator@popp.in` (Rhea Kapoor)
- **Decorator (4.6★)**: `kabir@popp.in` (Kabir Sharma)
- **Decorator (4.2★)**: `naina@popp.in` (Naina Verma)
- **Admin**: `admin@popp.in` (Aarav Mehta)

## 5. End-to-End Test Flow

1. **Client (`client@popp.in`)**: Browse catalog -> Filter by category/tier/search -> Tap **Customize & Book** -> Add add-ons, date, slot, address -> Confirm booking. Notice the booking starts as `Pending` and triggers the **Booking Confirmation & Thank-You Email**.
2. **Strict Decorator Isolation Check**: Sign in as **Kabir (`kabir@popp.in`)** or **Rhea (`decorator@popp.in`)** -> Verify the new `Pending` booking is completely invisible in `/api/decorator/tasks` and the Decorator UI.
3. **Admin Top-Rated Dispatch (`admin@popp.in`)**: Open **Dispatch** -> Select the `Pending` booking -> Choose the `★ Top Rated` decorator from the rating-ranked dropdown -> Enter `decorator_payout_inr` -> Click **Assign & Dispatch Task**. Both Client & Decorator receive automated emails + 1-tap WhatsApp buttons appear.
4. **Decorator Execution (`decorator@popp.in`)**: Refresh **My Tasks** -> Step through `Mark En Route` -> `Start Setup (In Progress)` -> `Complete Setup`. Each transition sends a **Live Status Update Email** to the client and provides a 1-tap **Send Update on WhatsApp** button.
5. **Client Invoice & Rating (`client@popp.in`)**: Open **My Bookings** -> View/Download HTML Invoice -> Submit 1–5 star rating & review (recalculates decorator's `avg_rating`).
6. **Admin Payout & Email Logs (`admin@popp.in`)**: Open **Payouts** -> Enter UPI/Bank Reference ID -> Click **Pay Decorator** (triggers **Payout Receipt Email** + WhatsApp confirmation). Open **Email Logs** to inspect every rendered HTML email.
