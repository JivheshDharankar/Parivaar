import os

# Keep backend tests hermetic even when a real backend/.env exists locally.
os.environ["PARIVAAR_DISABLE_DOTENV"] = "1"
os.environ["PARIVAAR_SEED_DEMO"] = "0"
