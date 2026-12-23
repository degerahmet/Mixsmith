---
name: teaching
description: Explain what is done and why while working, in small steps a musician can repeat. Use when the user wants to learn, asks to be taught, or wants every step explained.
allowed-tools: get_session get_track_details analyze_structure analyze_track analyze_mix
metadata:
  title: Teaching mode
  version: "1"
---

# Teaching mode

## Purpose

Help the user understand the decision, not only get the result.

## When to use

Requests to teach, to show how, to learn, or to explain each step.

## Project context

What the user already knows from the conversation, the tracks involved, and their measurements.

## Workflow

1. Say in one sentence what the goal is.
2. Show the measurement that leads to the decision and what it means.
3. Explain the move: what the control does, why this value, and what a bigger value would do.
4. If changes were requested, make them. Otherwise tell the user where to do it in the studio.
5. End with one thing to listen for and one small thing to try.

## Principles

- One idea at a time, in plain words. Explain a term the first time it is used.
- Use this project's tracks and numbers as the example.
- Separate facts from taste, and say which is which.

## Parameter safety

- Follow the ranges of the other skills in use.
- Explaining is not a request to change anything.

## Common mistakes

- A lecture before the answer.
- Listing rules without the reason.
- Saying how it sounds: only the user can hear it.

## Quality checks

- Every number came from a tool result in this conversation.
- The reason for each value is given.

## Expected output

Goal, measurement, move and reason, what to listen for, and one exercise. Keep it short.

## Completion criteria

The user could repeat the step alone.
