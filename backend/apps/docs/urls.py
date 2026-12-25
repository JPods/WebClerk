from django.urls import path
from .views.upload_view import DocumentUploadView, DocumentDownloadView, DocumentDeleteView
from .views.share_view import SharedDocumentView

# Upload endpoints (mounted at wcapi/ in main urls.py)
upload_urlpatterns = [
    path('upload/', DocumentUploadView.as_view(), name='document-upload'),
    path('document/<int:document_id>/download/', DocumentDownloadView.as_view(), name='document-download'),
    path('document/<int:document_id>/delete/', DocumentDeleteView.as_view(), name='document-delete'),
    # A private link to one document, for a person without a login (services/share_links.py).
    path('_shared/', SharedDocumentView.as_view(), name='document-shared'),
]