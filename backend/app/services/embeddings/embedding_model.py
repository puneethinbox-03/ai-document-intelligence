from sentence_transformers import SentenceTransformer


MODEL_NAME = "BAAI/bge-large-en-v1.5"
MODEL_REVISION = "d4aa6901d3a41ba39fb536a557fa166f842b0e09"
EMBEDDING_DIMENSION = 1024
NORMALIZE_EMBEDDINGS = True

_model = None


def get_embedding_model():
    global _model

    if _model is None:
        _model = SentenceTransformer(
            MODEL_NAME,
            revision=MODEL_REVISION,
        )

    return _model