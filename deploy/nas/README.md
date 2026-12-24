# NAS independent deployment

Use the nas-deploy branch. Copy secrets into .env and runtime.env on NAS only. Never commit them. PostgreSQL volumes and original files are independent of the ecommerce project. Run the database migrations on a fresh database before starting the app. Back up the database and originals together before updates. The update script stops for migration changes and needs a scheduled invocation with Docker permissions. It does not configure Cloud Run.
