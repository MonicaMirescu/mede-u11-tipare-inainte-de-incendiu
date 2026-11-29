"""Moving-block bootstrap: numai blocuri calendaristice complete din train."""
import numpy as np

from cp3.io import require
from .protocol import BLOCK_DAYS, BOOTSTRAP_SEEDS


def eligible_blocks(dates, splits, length=BLOCK_DAYS):
    dates = np.asarray(dates, dtype="datetime64[D]")
    splits = np.asarray(splits)
    require(len(dates) == len(splits) and length >= 1, "Calendar/bloc invalid")
    require(len(np.unique(dates)) == len(dates) and np.all(np.diff(dates).astype(int)>0), "Calendar nesortat sau duplicat")
    blocks = [np.arange(start, start+length) for start in range(len(dates)-length+1)
              if np.all(splits[start:start+length] == "train")
              and np.all(np.diff(dates[start:start+length]).astype(int) == 1)]
    require(bool(blocks), "Niciun bloc calendaristic complet în train")
    return np.asarray(blocks, dtype=np.int64)


def draw_indices(dates, splits, seed, length=BLOCK_DAYS):
    blocks = eligible_blocks(dates, splits, length)
    n = int(np.sum(np.asarray(splits) == "train"))
    rng = np.random.default_rng(seed)
    choices = rng.integers(len(blocks), size=(n+length-1)//length)
    return blocks[choices].ravel()[:n]


def all_draws(dates, splits):
    return np.stack([draw_indices(dates, splits, seed) for seed in BOOTSTRAP_SEEDS])


def coassignment(left, right):
    """Probabilitatea exactă ca două zile din grupurile date să primească aceeași etichetă."""
    left, right = np.asarray(left), np.asarray(right)
    if not len(left) or not len(right):
        return float("nan")
    return float(np.mean(left[:, None] == right[None, :]))


def within_assignment(labels):
    labels = np.asarray(labels)
    if len(labels)<2:
        return float("nan")
    counts = np.unique(labels, return_counts=True)[1]
    return float(np.sum(counts*(counts-1))/(len(labels)*(len(labels)-1)))
