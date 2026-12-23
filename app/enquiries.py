from fastapi import APIRouter

from app.database import get_connection
from app.email_service import send_enquiry_notification
from app.schemas import EnquiryCreate, EnquiryResponse


router = APIRouter(prefix="/api/enquiries", tags=["enquiries"])


@router.post("", response_model=EnquiryResponse, status_code=201)
def create_enquiry(payload: EnquiryCreate) -> EnquiryResponse:
    enquiry_data = {
        "name": payload.name.strip(),
        "email": str(payload.email).strip().lower(),
        "phone": payload.phone.strip(),
        "enquiry": payload.enquiry.strip(),
    }
    with get_connection() as connection:
        enquiry = connection.execute(
            """
            INSERT INTO enquiries (name, email, phone, enquiry, updated_at)
            VALUES (%s, %s, %s, %s, CURRENT_TIMESTAMP)
            RETURNING id, status, created_at
            """,
            (
                enquiry_data["name"],
                enquiry_data["email"],
                enquiry_data["phone"],
                enquiry_data["enquiry"],
            ),
        ).fetchone()

    email_sent = send_enquiry_notification(enquiry_data)
    return EnquiryResponse.model_validate({**enquiry, "email_sent": email_sent})