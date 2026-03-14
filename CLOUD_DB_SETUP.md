# Cloud Database Setup (Supabase PostgreSQL)

1. Create a Supabase project: https://supabase.com/dashboard
2. Open your project -> Settings -> Database.
3. Copy the connection string (URI). It looks like:
   postgresql://postgres:<password>@db.<project-ref>.supabase.co:5432/postgres
4. In this project folder, create `.env` from `.env.example` and fill:
   - `SECRET_KEY`
   - `DATABASE_URL` (your Supabase URI)
5. Install dependencies:
   pip install -r requirements.txt
6. Run app:
   python app.py

Notes:
- On first run, tables are auto-created and sample opportunities are seeded.
- All volunteers, organizations, opportunities, and applications are now stored in cloud PostgreSQL.
- If your provider gives `postgres://...`, app auto-converts it to `postgresql://...`.
