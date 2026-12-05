

# from typing import Optional, List, Literal
# from datetime import datetime
# from pydantic import BaseModel, EmailStr, Field, model_validator

# class SendOtpRequest(BaseModel):
#     email: EmailStr

# class VerifyOtpRequest(BaseModel):
#     email: EmailStr
#     otp_code: str

# class UserRegisterRequest(BaseModel):
#     name: str = Field(..., min_length=2, max_length=255)
#     email: EmailStr
#     password: str = Field(..., min_length=6)
#     otp_code: str
#     phone: Optional[str] = None
#     age: Optional[int] = None
#     location: Optional[str] = None
#     ref_code: Optional[str] = None  # ADDED (creator referral)

# class UserLoginRequest(BaseModel):
#     email: EmailStr
#     password: str

# class GoogleAuthRequest(BaseModel):
#     # The frontend sends the Google JWT token as 'credential'
#     credential: str 
#     ref_code: Optional[str] = None  # ADDED (creator referral)

# class UserResponse(BaseModel):
#     id: str
#     name: str
#     email: str
#     phone: Optional[str] = None
#     age: Optional[int] = None
#     location: Optional[str] = None
#     profile_image: Optional[str] = None
#     status: str
#     created_at: datetime
#     updated_at: datetime

#     class Config:
#         from_attributes = True

# class PackageResponse(BaseModel):
#     id: str
#     name: str
#     slug: str
#     description: str
#     price: float
#     access_type: str
#     is_active: bool

#     class Config:
#         from_attributes = True

# class JobCreateUpdateRequest(BaseModel):
#     title: str
#     company_name: str
#     category_id: str # it, non-it, banking
#     location: str
#     job_type: str = "Full-time"
#     work_mode: str = "Remote"
#     salary: str
#     experience: str
#     education: str
#     skills: List[str]
#     description: str
#     eligibility: str
#     requirements: str
#     additional_information: Optional[str] = None
#     apply_method: Literal["link", "phone", "both"] = "link"
#     application_url: Optional[str] = None
#     application_phone: Optional[str] = None
#     deadline: str
#     status: str = "Published"
#     poster_image: Optional[str] = None
#     rating: int = Field(default=0, ge=0, le=3)  # ADDED (stars): 0 = none, 1-3 stars

#     @model_validator(mode="after")
#     def validate_apply_fields(self):
#         # Treat empty strings as "not provided"
#         self.application_url = (self.application_url or "").strip() or None
#         self.application_phone = (self.application_phone or "").strip() or None

#         if self.apply_method in ("link", "both") and not self.application_url:
#             raise ValueError("Application URL is required for this apply method")
#         if self.apply_method in ("phone", "both") and not self.application_phone:
#             raise ValueError("Phone number is required for this apply method")

#         # Drop the unused field so stale data isn't kept
#         if self.apply_method == "link":
#             self.application_phone = None
#         elif self.apply_method == "phone":
#             self.application_url = None
#         return self

# class JobResponse(BaseModel):
#     id: str
#     title: str
#     slug: str
#     company_name: str
#     category_id: str
#     location: str
#     job_type: str
#     work_mode: str
#     salary: str
#     experience: str
#     education: str
#     skills: List[str]
#     description: str
#     eligibility: str
#     requirements: str
#     additional_information: Optional[str] = None
#     apply_method: str = "link"
#     application_url: Optional[str] = None
#     application_phone: Optional[str] = None
#     deadline: str
#     status: str
#     created_at: datetime
#     updated_at: datetime
#     poster_image: Optional[str] = None
#     rating: int = 0  # ADDED (stars)

#     class Config:
#         from_attributes = True

# class CreateOrderRequest(BaseModel):
#     package_id: str
#     ref_code: Optional[str] = None  # ADDED (creator referral)

# razaropay
# class VerifyPaymentRequest(BaseModel):
#     package_id: str
#     razorpay_order_id: str
#     razorpay_payment_id: str
#     razorpay_signature: str
#     is_simulated: Optional[bool] = False




# class PaymentResponse(BaseModel):
#     id: str
#     user_id: str
#     package_id: str
#     order_id: str
#     payment_id: str
#     amount: float
#     currency: str
#     gateway: str
#     status: str
#     created_at: datetime

#     class Config:
#         from_attributes = True









from typing import Optional, List, Literal
from datetime import datetime
from pydantic import BaseModel, EmailStr, Field, model_validator


class SendOtpRequest(BaseModel):
    email: EmailStr


class VerifyOtpRequest(BaseModel):
    email: EmailStr
    otp_code: str


class UserRegisterRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=255)
    email: EmailStr
    password: str = Field(..., min_length=6)
    otp_code: str
    phone: Optional[str] = None
    age: Optional[int] = None
    location: Optional[str] = None
    ref_code: Optional[str] = None  # ADDED (creator referral)


class UserLoginRequest(BaseModel):
    email: EmailStr
    password: str


class GoogleAuthRequest(BaseModel):
    # The frontend sends the Google JWT token as 'credential'
    credential: str
    ref_code: Optional[str] = None  # ADDED (creator referral)


class UserResponse(BaseModel):
    id: str
    name: str
    email: str
    phone: Optional[str] = None
    age: Optional[int] = None
    location: Optional[str] = None
    profile_image: Optional[str] = None
    status: str
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class PackageResponse(BaseModel):
    id: str
    name: str
    slug: str
    description: str
    price: float
    access_type: str
    is_active: bool

    class Config:
        from_attributes = True


class JobCreateUpdateRequest(BaseModel):
    title: str
    company_name: str
    category_id: str  # it, non-it, banking
    location: str
    job_type: str = "Full-time"
    work_mode: str = "Remote"
    salary: str
    experience: str
    education: str
    skills: List[str]
    description: str
    eligibility: str
    requirements: str
    additional_information: Optional[str] = None
    apply_method: Literal["link", "phone", "both"] = "link"
    application_url: Optional[str] = None
    application_phone: Optional[str] = None
    deadline: str
    status: str = "Published"
    poster_image: Optional[str] = None
    rating: int = Field(default=0, ge=0, le=3)  # ADDED (stars): 0 = none, 1-3 stars

    @model_validator(mode="after")
    def validate_apply_fields(self):
        # Treat empty strings as "not provided"
        self.application_url = (self.application_url or "").strip() or None
        self.application_phone = (self.application_phone or "").strip() or None

        if self.apply_method in ("link", "both") and not self.application_url:
            raise ValueError("Application URL is required for this apply method")
        if self.apply_method in ("phone", "both") and not self.application_phone:
            raise ValueError("Phone number is required for this apply method")

        # Drop the unused field so stale data isn't kept
        if self.apply_method == "link":
            self.application_phone = None
        elif self.apply_method == "phone":
            self.application_url = None
        return self


class JobResponse(BaseModel):
    id: str
    title: str
    slug: str
    company_name: str
    category_id: str
    location: str
    job_type: str
    work_mode: str
    salary: str
    experience: str
    education: str
    skills: List[str]
    description: str
    eligibility: str
    requirements: str
    additional_information: Optional[str] = None
    apply_method: str = "link"
    application_url: Optional[str] = None
    application_phone: Optional[str] = None
    deadline: str
    status: str
    created_at: datetime
    updated_at: datetime
    poster_image: Optional[str] = None
    rating: int = 0  # ADDED (stars)

    class Config:
        from_attributes = True


class CreateOrderRequest(BaseModel):
    package_id: str
    ref_code: Optional[str] = None  # ADDED (creator referral)


class VerifyPaymentRequest(BaseModel):
    package_id: str
    razorpay_order_id: str
    razorpay_payment_id: str
    razorpay_signature: str
    is_simulated: Optional[bool] = False


class PaymentResponse(BaseModel):
    id: str
    user_id: str
    package_id: str
    order_id: str
    payment_id: str
    amount: float
    currency: str
    gateway: str
    status: str
    created_at: datetime

    class Config:
        from_attributes = True