# MOHERA FastAPI backend

Provides email OTP verification, signup, login, the current-user endpoint, and public enquiries backed by PostgreSQL.

## Setup

1. Create a virtual environment and install dependencies:

   ```powershell
   cd backend
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

2. Copy `.env.example` to `.env`. Put the Vercel Postgres connection string in `DATABASE_URL`, generate a long random `JWT_SECRET`, and configure SMTP. Keep `.env` private.

3. Run the SQL in the workspace-root `schema.sql` against your Vercel Postgres database.

4. Start the API:

   ```powershell
   uvicorn app.main:app --reload --port 8000
   ```

Interactive API docs are available at `http://localhost:8000/docs`.

## Endpoints

- `POST /api/auth/send-otp` with `{ "email": "name@example.com" }` sends a four-digit email code. Codes expire and are rate-limited.
- `POST /api/auth/verify-otp` with `{ "email": "name@example.com", "code": "1234" }` verifies the latest code.
- `POST /api/auth/signup` with `{ "name": "Full Name", "email": "name@example.com", "phone": "+1 555 0100", "password": "...", "confirm_password": "..." }` creates the account after verification and returns a bearer token.
- `POST /api/auth/login` with `{ "email": "name@example.com", "password": "..." }` returns a bearer token.
- `POST /api/auth/password-reset/send-otp` sends a password-reset code when an account exists for the email.
- `POST /api/auth/password-reset` with `{ "email": "name@example.com", "code": "1234", "new_password": "...", "confirm_password": "..." }` resets the password.
- `GET /api/auth/me` returns the signed-in user. Send `Authorization: Bearer <access_token>`.
- `POST /api/enquiries` with `{ "name": "Full Name", "email": "name@example.com", "phone": "+1 555 0100", "enquiry": "Your message" }` saves an enquiry without requiring login.
- Cart, address-book, and authenticated order endpoints require a bearer token. Guest checkout accepts product IDs and quantities; the API loads current product names and prices from the database.
- `GET /api/health` checks database connectivity only; it does not send email.

Checkout supports Cash on Delivery and WhatsApp payment assistance. WhatsApp payment assistance creates a pending order, then displays the order ID, WhatsApp QR code, and a prefilled WhatsApp message so the customer can continue with the team. No online payment gateway is connected.

Configure `CORS_ORIGINS` as a comma-separated list of the frontend origins, including the deployed frontend URL. The React authentication, enquiry, cart, address, and checkout flows call these API endpoints.