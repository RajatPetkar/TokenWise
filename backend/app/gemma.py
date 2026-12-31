"""CPU LoRA for the final Gemma 3 1B FFN projection. Loaded only in the worker."""

from dataclasses import dataclass
import heapq
import io
import math

import gguf
import numpy as np


LAYER = "blk.25.ffn_down.weight"
RANK = 8
RATE = 0.005
EPS = 1e-6


class Tokenizer:
    """SentencePiece BPE using the scores, whitespace marker and bytes in this GGUF."""

    def __init__(self, reader):
        self.pieces = reader.fields["tokenizer.ggml.tokens"].contents()
        self.ids = {s: i for i, s in enumerate(self.pieces)}
        self.scores = reader.fields["tokenizer.ggml.scores"].contents()
        if self.pieces[105:108] != ["<start_of_turn>", "<end_of_turn>", "\n"]:
            raise ValueError("Unsupported Gemma chat vocabulary.")

    def encode(self, text):
        # Merge adjacent pieces in score order, resolving ties from left to right.
        parts = list(text.replace(" ", "▁"))
        n = len(parts)
        prev, nxt = list(range(-1, n - 1)), list(range(1, n + 1))
        queue = []

        def offer(i):
            if i < 0 or nxt[i] == n:
                return
            merged = parts[i] + parts[nxt[i]]
            token = self.ids.get(merged)
            if token is not None and token > 106:
                heapq.heappush(queue, (-self.scores[token], i, merged))

        for i in range(n):
            offer(i)
        while queue:
            _, i, piece = heapq.heappop(queue)
            j = nxt[i]
            if not parts[i] or j == n or parts[i] + parts[j] != piece:
                continue
            parts[i], parts[j] = piece, ""
            nxt[i] = nxt[j]
            if nxt[i] < n:
                prev[nxt[i]] = i
            offer(prev[i])
            offer(i)
        tokens = []
        for piece in filter(None, parts):
            if piece in self.ids:
                tokens.append(self.ids[piece])
            else:
                tokens.extend(self.ids[f"<0x{byte:02X}>"] for byte in piece.encode())
        return tokens

    def pair(self, prompt, answer):
        prefix = [2, 105, *self.encode("user\n" + prompt), 106, 107, 105, *self.encode("model\n")]
        targets = [*self.encode(answer), 106]
        return prefix + targets[:-1], targets


def rms(x, weight):
    return x * (1 / np.sqrt(np.mean(x * x, axis=-1, keepdims=True) + EPS)) * weight


def rms_grad(x, weight, grad):
    inverse = 1 / np.sqrt(np.mean(x * x, axis=-1, keepdims=True) + EPS)
    z = x * inverse
    g = grad * weight
    return (g - z * np.mean(g * z, axis=-1, keepdims=True)) * inverse


def rotate(x, base):
    half = x.shape[-1] // 2
    theta = np.outer(np.arange(len(x)), base ** (-np.arange(half) / half))
    c, s = np.cos(theta)[:, None].astype("f"), np.sin(theta)[:, None].astype("f")
    a, b = np.split(x, 2, axis=-1)
    return np.concatenate([a * c - b * s, a * s + b * c], axis=-1)


def attention(q, k, v):
    # One KV head, four query heads. Each example starts its own RoPE positions.
    weights = q.transpose(1, 0, 2) @ k[:, 0].T / 16
    weights[:, *np.triu_indices(len(q), 1)] = -np.inf
    weights -= weights.max(axis=-1, keepdims=True)
    np.exp(weights, out=weights)
    weights /= weights.sum(axis=-1, keepdims=True)
    return (weights @ v[:, 0]).transpose(1, 0, 2).reshape(len(q), -1)


def decode(tensor, indices=slice(None)):
    return gguf.dequantize(tensor.data[indices], tensor.tensor_type).astype("f", copy=False)


@dataclass
class Features:
    inputs: np.ndarray
    down: np.ndarray
    residual: np.ndarray
    post: np.ndarray
    output: np.ndarray
    labels: np.ndarray
    train: np.ndarray


def features(tensors, pairs, progress):
    """Run the frozen layers once, keeping only answer prediction positions."""
    lengths = [len(ids) for ids, _, _ in pairs]
    labels = np.concatenate([targets for _, targets, _ in pairs])
    train = np.concatenate([np.full(len(targets), learn) for _, targets, learn in pairs])
    positions = np.concatenate(
        [np.arange(end - len(targets), end) for end, (_, targets, _) in zip(np.cumsum(lengths), pairs)]
    )
    all_ids = np.concatenate([ids for ids, _, _ in pairs])
    x = decode(tensors["token_embd.weight"], all_ids) * math.sqrt(1152)
    for layer in range(26):
        progress(layer)

        def weight(name):
            return decode(tensors[f"blk.{layer}.{name}.weight"])

        h = rms(x, weight("attn_norm"))
        q = rms((h @ weight("attn_q").T).reshape(-1, 4, 256), weight("attn_q_norm"))
        k = rms((h @ weight("attn_k").T).reshape(-1, 1, 256), weight("attn_k_norm"))
        v = (h @ weight("attn_v").T).reshape(-1, 1, 256)
        base = 1_000_000 if (layer + 1) % 6 == 0 else 10_000
        context = []
        start = 0
        for length in lengths:
            span = slice(start, start + length)
            context.append(attention(rotate(q[span], base), rotate(k[span], base), v[span]))
            start += length
        x += rms(np.concatenate(context) @ weight("attn_output").T, weight("post_attention_norm"))
        if layer == 25:
            x = x[positions]
        h = rms(x, weight("ffn_norm"))
        gate = h @ weight("ffn_gate").T
        gelu = 0.5 * gate * (1 + np.tanh(0.79788456 * (gate + 0.044715 * gate**3)))
        inputs = gelu * (h @ weight("ffn_up").T)
        down = inputs @ weight("ffn_down").T
        post = weight("post_ffw_norm")
        if layer == 25:
            return Features(inputs, down, x, post, decode(tensors["output_norm.weight"]), labels, train)
        x += rms(down, post)


def cross_entropy(x, labels, blocks):
    """Exact full-vocabulary softmax and gradient in bounded memory.

    Accumulate the partition function and its weighted embedding sum with a
    running maximum. This avoids materializing the full float32 LM head.
    """
    n = len(x)
    peak = np.full(n, -np.inf, dtype="f")
    predicted = np.zeros(n, dtype=int)
    total = np.zeros(n, dtype="f")
    grad = np.zeros_like(x)
    targets = np.zeros_like(x)
    for start, block in blocks:
        logits = x @ block.T
        local = logits.argmax(axis=1)
        high = logits[np.arange(n), local]
        predicted = np.where(high > peak, local + start, predicted)
        updated = np.maximum(high, peak)
        scale = np.exp(peak - updated)
        peak = updated
        logits -= peak[:, None]
        np.exp(logits, out=logits)
        total = total * scale + logits.sum(axis=1)
        grad *= scale[:, None]
        grad += logits @ block
        select = (labels >= start) & (labels < start + len(block))
        targets[select] = block[labels[select] - start]
    # Clamp tiny negative roundoff when the target probability is nearly one.
    loss = np.maximum(0, peak + np.log(total) - np.sum(x * targets, axis=1))
    return loss, predicted, grad / total[:, None] - targets


def evaluate(f, a, b, blocks):
    low = f.inputs @ a
    down = f.down + low @ b
    residual = f.residual + rms(down, f.post)
    loss, prediction, grad = cross_entropy(rms(residual, f.output), f.labels, blocks)
    grad[~f.train] = 0
    grad /= f.train.sum()
    grad = rms_grad(down, f.post, rms_grad(residual, f.output, grad))
    return loss, prediction, (f.inputs.T @ (grad @ b.T), low.T @ grad)


def optimize(f, blocks, epochs, report):
    """Full-batch Adam. Epoch zero measures the untouched base model."""
    rng = np.random.default_rng(42)
    a = rng.standard_normal((f.inputs.shape[1], RANK), dtype="f") / math.sqrt(f.inputs.shape[1])
    b = np.zeros((RANK, f.down.shape[1]), dtype="f")
    states = [(np.zeros_like(p), np.zeros_like(p)) for p in (a, b)]
    monitor = ~f.train if (~f.train).any() else f.train
    best = None
    for epoch in range(epochs + 1):
        loss, predicted, grads = evaluate(f, a, b, blocks())
        if not np.isfinite(loss).all():
            raise ValueError("Numerical error. Try a smaller set of examples.")
        score = float(loss[monitor].mean())
        if best is None or score < best[0]:
            best = (score, epoch, a.copy(), b.copy())
        report(epoch, best[1], loss, predicted == f.labels)
        if epoch == epochs:
            break
        for p, (m, v), grad in zip((a, b), states, grads):
            m *= 0.9
            m += 0.1 * grad
            v *= 0.999
            v += 0.001 * grad**2
            p -= (
                RATE * (m / (1 - 0.9 ** (epoch + 1))) / (np.sqrt(v / (1 - 0.999 ** (epoch + 1))) + 1e-8)
            )
    if best[1] == 0:
        return None
    out = io.BytesIO()
    np.savez(out, a=best[2], b=best[3])
    return out.getvalue()


def merge(reader, checkpoint, dest):
    """Replace one projection with its merged FP16 weights in a new GGUF.

    Keep the original metadata and all other quantized tensors byte-for-byte.
    The GGUF tensor table stores offsets relative to the aligned data area.
    """
    import struct

    layer = next(t for t in reader.tensors if t.name == LAYER)
    with np.load(io.BytesIO(checkpoint), allow_pickle=False) as weights:
        merged = (decode(layer) + (weights["a"] @ weights["b"]).T).astype("<f2")
    if not np.isfinite(merged).all():
        raise ValueError("Cannot export non-finite weights.")
    header = bytearray(reader.data[: reader.data_offset])
    growth = merged.nbytes - layer.n_bytes
    if growth % reader.alignment:
        raise ValueError("Unsupported GGUF alignment.")
    for tensor in reader.tensors:
        # The last two tensor descriptor fields are uint32 type and uint64 offset.
        pos = tensor.field.offset + sum(p.nbytes for p in tensor.field.parts[:-2])
        if tensor.name == LAYER:
            struct.pack_into("<I", header, pos, int(gguf.GGMLQuantizationType.F16))
        elif tensor.data_offset > layer.data_offset:
            struct.pack_into("<Q", header, pos + 4, tensor.data_offset - reader.data_offset + growth)
    with open(dest, "wb") as out:
        out.write(header)
        out.write(reader.data[reader.data_offset : layer.data_offset])
        out.write(merged)
        out.write(reader.data[layer.data_offset + layer.n_bytes :])
