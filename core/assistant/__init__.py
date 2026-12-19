"""The AI assistant (M5): matter summaries, draft replies, questions about a matter.

Everything it produces is a proposal for a lawyer to read and check. It follows the
same rules as the classifier (core/ai): the firm opts in to external providers,
personal data is replaced by placeholders before anything is sent, and every model
call is written to the audit log with the model that answered.
"""
