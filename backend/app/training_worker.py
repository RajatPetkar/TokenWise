"""Isolated CPU worker. Only structured progress and metrics leave stdout."""

import hashlib
import json
from pathlib import Path
import sys

import gguf
import numpy as np

from . import gemma


def emit(**event):
    print(json.dumps(event, allow_nan=False), flush=True)


def metric(loss, hits, mask):
    if not mask.any():
        return None
    return dict(loss=round(float(loss[mask].mean()), 6), accuracy=round(float(hits[mask].mean()), 5))


def train(reader, data, folder):
    tokenizer = gemma.Tokenizer(reader)
    pairs = []
    counts = []
    for sample in data["examples"]:
        ids, targets = tokenizer.pair(sample["prompt"], sample["content"])
        if len(ids) > 512:
            raise ValueError(f"Example #{sample['id']} exceeds 512 tokens. Shorten it in Memory.")
        pairs.append((ids, targets, sample["split"] == "train"))
        counts.append(
            dict(id=sample["id"], promptTokens=len(ids) + 1 - len(targets), answerTokens=len(targets))
        )
    if sum(len(ids) for ids, _, _ in pairs) > 2048 or sum(len(y) for _, y, _ in pairs) > 768:
        raise ValueError(
            "Choose fewer examples. A run supports 2,048 input positions and 768 answer tokens."
        )
    emit(counts=counts)
    tensors = {t.name: t for t in reader.tensors}
    del tokenizer
    f = gemma.features(
        tensors, pairs, lambda i: emit(stage=f"Encoding layer {i + 1} of 26", percent=5 + i)
    )
    embedding = tensors["token_embd.weight"]

    def blocks():
        for i in range(0, len(embedding.data), 8192):
            yield i, gemma.decode(embedding, slice(i, i + 8192))

    def report(epoch, best, loss, hits):
        start = 0
        examples = []
        for row in counts:
            end = start + row["answerTokens"]
            examples.append(
                dict(
                    id=row["id"],
                    loss=round(float(loss[start:end].mean()), 6),
                    accuracy=round(float(hits[start:end].mean()), 5),
                )
            )
            start = end
        emit(
            stage=f"Epoch {epoch} of {data['epochs']}",
            percent=32 + int(66 * epoch / data["epochs"]),
            best=best,
            point=dict(
                epoch=epoch,
                train=metric(loss, hits, f.train),
                validation=metric(loss, hits, ~f.train),
                examples=examples,
            ),
        )

    emit(stage="Evaluating base model", percent=31)
    checkpoint = gemma.optimize(f, blocks, data["epochs"], report)
    if checkpoint:
        (folder / "weights.npz").write_bytes(checkpoint)


def main(folder):
    data = json.load(sys.stdin)
    path = Path(data["path"])
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != data["digest"]:
            raise ValueError("The base model changed. Download gemma3:1b again.")
    emit(stage="Reading Gemma weights and vocabulary", percent=3)
    reader = gguf.GGUFReader(path)
    fields = reader.fields
    if (
        fields["general.architecture"].contents() != "gemma3"
        or fields["gemma3.block_count"].contents() != 26
        or fields["gemma3.embedding_length"].contents() != 1152
    ):
        raise ValueError("This trainer requires the Gemma 3 1B text model.")
    if data["mode"] == "merge":
        emit(stage="Merging the best checkpoint", percent=35)
        gemma.merge(reader, (folder / "weights.npz").read_bytes(), folder / "model.gguf")
    else:
        train(reader, data, folder)


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]))
    except ValueError as exc:
        emit(error=str(exc)[:200])
        sys.exit(1)
