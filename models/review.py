# coding: utf-8
from sqlalchemy import Column, Date, DateTime, ForeignKey, Index, String, TIMESTAMP, Table, Text, text
from sqlalchemy.dialects.mysql import BIGINT, INTEGER, SMALLINT
from sqlalchemy.orm import relationship
from sqlalchemy.orm import declarative_base
from utils.dialect import CaseInsensitive

Base = declarative_base()
metadata = Base.metadata


class ReviewEntity(Base):
    __tablename__ = 'review_entity'
    __table_args__ = {'comment': 'Review entities'}

    entity_id = Column(SMALLINT(5), primary_key=True, comment='Review entity ID')
    entity_code = Column(String(32), nullable=False, comment='Review entity code')


class ReviewStatu(Base):
    __tablename__ = 'review_status'
    __table_args__ = {'comment': 'Review statuses'}

    status_id = Column(SMALLINT(5), primary_key=True, comment='Status ID')
    status_code = Column(String(32), nullable=False, comment='Status code')


class StoreWebsite(Base):
    __tablename__ = 'store_website'
    __table_args__ = {'comment': 'Websites'}

    website_id = Column(SMALLINT(5), primary_key=True, comment='Website ID')
    code = Column(String(32), unique=True, comment='Code')
    name = Column(String(64), comment='Website Name')
    sort_order = Column(SMALLINT(5), nullable=False, index=True, server_default=text("0"), comment='Sort Order')
    default_group_id = Column(SMALLINT(5), nullable=False, index=True, server_default=text("0"), comment='Default Group ID')
    is_default = Column(SMALLINT(5), server_default=text("0"), comment='Defines Is Website Default')


class Review(Base):
    __tablename__ = 'review'
    __table_args__ = {'comment': 'Review base information'}

    review_id = Column(BIGINT(20), primary_key=True, comment='Review ID')
    created_at = Column(TIMESTAMP, nullable=False, server_default=text("current_timestamp()"), comment='Review create date')
    entity_id = Column(ForeignKey('review_entity.entity_id', ondelete='CASCADE'), nullable=False, index=True, server_default=text("0"), comment='Entity ID')
    entity_pk_value = Column(INTEGER(10), nullable=False, index=True, server_default=text("0"), comment='Product ID')
    status_id = Column(ForeignKey('review_status.status_id'), nullable=False, index=True, server_default=text("0"), comment='Status code')

    entity = relationship('ReviewEntity')
    status = relationship('ReviewStatu')
    stores = relationship('Store', secondary='review_store')


class StoreGroup(Base):
    __tablename__ = 'store_group'
    __table_args__ = {'comment': 'Store Groups'}

    group_id = Column(SMALLINT(5), primary_key=True, comment='Group ID')
    website_id = Column(ForeignKey('store_website.website_id', ondelete='CASCADE'), nullable=False, index=True, server_default=text("0"), comment='Website ID')
    name = Column(String(255), nullable=False, comment='Store Group Name')
    root_category_id = Column(INTEGER(10), nullable=False, server_default=text("0"), comment='Root Category ID')
    default_store_id = Column(SMALLINT(5), nullable=False, index=True, server_default=text("0"), comment='Default Store ID')
    code = Column(String(32), unique=True, comment='Store group unique code')

    website = relationship('StoreWebsite')


class Store(Base):
    __tablename__ = 'store'
    __table_args__ = (
        Index('STORE_IS_ACTIVE_SORT_ORDER', 'is_active', 'sort_order'),
        {'comment': 'Stores'}
    )

    store_id = Column(SMALLINT(5), primary_key=True, comment='Store ID')
    code = Column(String(32), unique=True, comment='Code')
    website_id = Column(ForeignKey('store_website.website_id', ondelete='CASCADE'), nullable=False, index=True, server_default=text("0"), comment='Website ID')
    group_id = Column(ForeignKey('store_group.group_id', ondelete='CASCADE'), nullable=False, index=True, server_default=text("0"), comment='Group ID')
    name = Column(String(255), nullable=False, comment='Store Name')
    sort_order = Column(SMALLINT(5), nullable=False, server_default=text("0"), comment='Store Sort Order')
    is_active = Column(SMALLINT(5), nullable=False, server_default=text("0"), comment='Store Activity')

    group = relationship('StoreGroup')
    website = relationship('StoreWebsite')


class CustomerEntity(Base):
    __tablename__ = 'customer_entity'
    __table_args__ = (
        Index('CUSTOMER_ENTITY_EMAIL_WEBSITE_ID', 'email', 'website_id', unique=True),
        {'comment': 'Customer Entity'}
    )

    entity_id = Column(INTEGER(10), primary_key=True, comment='Entity ID')
    website_id = Column(ForeignKey('store_website.website_id', ondelete='SET NULL'), index=True, comment='Website ID')
    email = Column(CaseInsensitive(255), comment='Email')
    group_id = Column(SMALLINT(5), nullable=False, server_default=text("0"), comment='Group ID')
    increment_id = Column(String(50), comment='Increment ID')
    store_id = Column(ForeignKey('store.store_id', ondelete='SET NULL'), index=True, server_default=text("0"), comment='Store ID')
    created_at = Column(TIMESTAMP, nullable=False, server_default=text("current_timestamp()"), comment='Created At')
    updated_at = Column(TIMESTAMP, nullable=False, server_default=text("current_timestamp() ON UPDATE current_timestamp()"), comment='Updated At')
    is_active = Column(SMALLINT(5), nullable=False, server_default=text("1"), comment='Is Active')
    disable_auto_group_change = Column(SMALLINT(5), nullable=False, server_default=text("0"), comment='Disable automatic group change based on VAT ID')
    created_in = Column(String(255), comment='Created From')
    prefix = Column(String(40), comment='Name Prefix')
    firstname = Column(String(255), index=True, comment='First Name')
    middlename = Column(String(255), comment='Middle Name/Initial')
    lastname = Column(String(255), index=True, comment='Last Name')
    suffix = Column(String(40), comment='Name Suffix')
    dob = Column(Date, comment='Date of Birth')
    password_hash = Column(String(128), comment='Password_hash')
    rp_token = Column(String(128), comment='Reset password token')
    rp_token_created_at = Column(DateTime, comment='Reset password token creation time')
    default_billing = Column(INTEGER(10), comment='Default Billing Address')
    default_shipping = Column(INTEGER(10), comment='Default Shipping Address')
    taxvat = Column(String(50), comment='Tax/VAT Number')
    confirmation = Column(String(64), comment='Is Confirmed')
    gender = Column(SMALLINT(5), comment='Gender')
    failures_num = Column(SMALLINT(6), server_default=text("0"), comment='Failure Number')
    first_failure = Column(TIMESTAMP, comment='First Failure')
    lock_expires = Column(TIMESTAMP, comment='Lock Expiration Date')

    store = relationship('Store')
    website = relationship('StoreWebsite')


class ReviewEntitySummary(Base):
    __tablename__ = 'review_entity_summary'
    __table_args__ = {'comment': 'Review aggregates'}

    primary_id = Column(BIGINT(20), primary_key=True, comment='Summary review entity ID')
    entity_pk_value = Column(BIGINT(20), nullable=False, server_default=text("0"), comment='Product ID')
    entity_type = Column(SMALLINT(6), nullable=False, server_default=text("0"), comment='Entity type ID')
    reviews_count = Column(SMALLINT(6), nullable=False, server_default=text("0"), comment='Qty of reviews')
    rating_summary = Column(SMALLINT(6), nullable=False, server_default=text("0"), comment='Summarized rating')
    store_id = Column(ForeignKey('store.store_id', ondelete='CASCADE'), nullable=False, index=True, server_default=text("0"), comment='Store ID')

    store = relationship('Store')


t_review_store = Table(
    'review_store', metadata,
    Column('review_id', ForeignKey('review.review_id', ondelete='CASCADE'), primary_key=True, nullable=False, comment='Review ID'),
    Column('store_id', ForeignKey('store.store_id', ondelete='CASCADE'), primary_key=True, nullable=False, index=True, comment='Store ID'),
    comment='Review Store'
)


class ReviewDetail(Base):
    __tablename__ = 'review_detail'
    __table_args__ = {'comment': 'Review detail information'}

    detail_id = Column(BIGINT(20), primary_key=True, comment='Review detail ID')
    review_id = Column(ForeignKey('review.review_id', ondelete='CASCADE'), nullable=False, index=True, server_default=text("0"), comment='Review ID')
    store_id = Column(ForeignKey('store.store_id', ondelete='SET NULL'), index=True, server_default=text("0"), comment='Store ID')
    title = Column(String(255), nullable=False, comment='Title')
    detail = Column(Text, nullable=False, comment='Detail description')
    nickname = Column(String(128), nullable=False, comment='User nickname')
    customer_id = Column(ForeignKey('customer_entity.entity_id', ondelete='SET NULL'), index=True, comment='Customer ID')

    customer = relationship('CustomerEntity')
    review = relationship('Review')
    store = relationship('Store')
