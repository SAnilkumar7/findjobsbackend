# ------------------------------------------------------------------
# PASTE THIS AT THE VERY BOTTOM OF backend/models.py  (nothing else in models.py changes).
# It uses names models.py already imports: Column, String, Numeric, DateTime, ForeignKey,
# Index, datetime, generate_uuid, Base.
#
# The table is created automatically on the next backend start, because
# database.init_db() runs Base.metadata.create_all. No manual SQL is needed.
# ------------------------------------------------------------------

class SmepayOrder(Base):
    """
    One row per SMEPay checkout attempt (a 'pending order').
    The existing `payments` table is still written ONLY when a payment is verified as
    successful, exactly like before, so history, access and referral logic stay unchanged.
    """
    __tablename__ = "smepay_orders"

    id = Column(String, primary_key=True, default=generate_uuid)
    our_ref = Column(String(64), unique=True, nullable=False, index=True)   # random, unguessable
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    package_id = Column(String, ForeignKey("packages.id"), nullable=False)
    amount = Column(Numeric(10, 2), nullable=False)                         # price taken from OUR DB
    smepay_slug = Column(String(255), nullable=True, index=True)            # returned by SMEPay
    status = Column(String(20), default="CREATED", nullable=False)          # CREATED / SUCCESS / FAILED
    last_checked_at = Column(DateTime, nullable=True)                       # throttles validate calls
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    paid_at = Column(DateTime, nullable=True)

    __table_args__ = (
        Index("idx_smepay_user_status_created", "user_id", "status", "created_at"),
    )