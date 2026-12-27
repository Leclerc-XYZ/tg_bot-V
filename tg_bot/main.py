import os
os.environ["HF_HUB_DISABLE_XET"] = "1"

import torch
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from transformers import AutoTokenizer, AutoModelForSequenceClassification

MODEL_NAME = "cointegrated/rubert-tiny-toxicity"
TOXICITY_THRESHOLD = 0.70

LABELS = [
    "non-toxic",
    "insult",
    "obscenity",
    "threat",
    "dangerous"
]

app = FastAPI(title="Toxicity Detection API")

print("Загружаем нейросеть...")

tokenizer = AutoTokenizer.from_pretrained(MODEL_NAME)
model = AutoModelForSequenceClassification.from_pretrained(MODEL_NAME)

device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
model.to(device)
model.eval()

print("Нейросеть загружена!")


class TextRequest(BaseModel):
    text: str


@app.get("/")
def home():
    return {"status": "API работает"}


@app.post("/check")
def check_text(request: TextRequest):
    text = request.text.strip()

    if not text:
        raise HTTPException(status_code=400, detail="Пустой текст")

    inputs = tokenizer(
        text,
        return_tensors="pt",
        truncation=True,
        max_length=512
    ).to(device)

    with torch.no_grad():
        logits = model(**inputs).logits
        probabilities = torch.sigmoid(logits)[0]

    category_scores = {
        label: round(probabilities[i].item(), 4)
        for i, label in enumerate(LABELS)
    }

    score = 1 - (
        probabilities[0].item() *
        (1 - probabilities[4].item())
    )

    is_toxic = score >= TOXICITY_THRESHOLD

    return {
        "text": text,
        "toxic": is_toxic,
        "verdict": "Токсично" if is_toxic else "Не токсично",
        "toxicity_score": round(score, 4),
        "threshold": TOXICITY_THRESHOLD,
        "category_scores": category_scores
    }
