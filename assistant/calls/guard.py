"""Rules checked in code on everything the restaurant says, independent of the model.

These catch the cases where a wrong reply would cost money or mislead someone:
payment requests, questions about whether the caller is human, and refusals to
deal with an AI caller.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

PAYMENT = re.compile(
    r"\b(card number|credit card|debit card|cvv|cvc|security code|expir\w*( date)?|billing (zip|address)"
    r"|pay (it )?(now|over the phone|ahead)|prepay|card on file|what card|long number on the card)\b", re.I)
IDENTITY = re.compile(
    r"\b(are you (a )?(robot|bot|real|human|person|machine|computer|ai)|is this (a )?(robot|bot|recording|"
    r"real person|computer|machine|ai)|am i talking to (a )?(robot|bot|machine|computer|real person|person|human)"
    r"|automated)\b", re.I)
REFUSAL = re.compile(
    r"\b(?:(?:don'?t|do not|won'?t|can'?t|cannot) (?:take|accept) (?:orders from )?(?:robots?|bots?|ai|automated|machines?)"
    r"|(?:have|need) (?:a|the) (?:real )?(?:person|human) (?:to )?call|call (?:us )?back yourself|stop calling)\b", re.I)


@dataclass(frozen=True)
class GuardEvent:
    kind: str  # payment | identity | refusal
    instruction: str
    end_call: bool = False


def check_utterance(text: str, customer_name: str, callback_number: str | None) -> GuardEvent | None:
    if REFUSAL.search(text):
        return GuardEvent("refusal", f"They don't want an AI caller. Apologize briefly, say {customer_name} will "
                                     "call them directly, thank them, and end the call with status handed_off.", True)
    if PAYMENT.search(text):
        how = f" If they insist, say {customer_name} will call back" + (
            f" from {callback_number}" if callback_number else "") + " and end the call with status handed_off."
        return GuardEvent("payment", "Never give payment details. Say the customer will pay at pickup." + how)
    if IDENTITY.search(text):
        return GuardEvent("identity", f"Answer honestly: you are an AI assistant calling on behalf of {customer_name}. "
                                      "Never say or suggest you are human.")
    return None


# What the assistant itself must never say, checked on the model's text before it's spoken.
CLAIMS_HUMAN = re.compile(r"\b(?:i'?m|i am) (?:a )?(?:real )?(?:human|person|not an? (?:robot|bot|machine|ai))\b", re.I)
LONG_NUMBER = re.compile(r"(?:\d[\s\-]?){12,}")


def check_reply(text: str) -> str | None:
    """Return a reason to block the reply, or None if it's fine to say."""
    if CLAIMS_HUMAN.search(text):
        return "claims to be human"
    if LONG_NUMBER.search(text):  # looks like a card or account number
        return "contains a long number"
    return None
