from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
import os

@csrf_exempt
def test_page(request):
    """Página de prueba para verificar conexión desde el celular"""
    # El archivo está en el directorio raíz del proyecto
    html_path = os.path.join(os.path.dirname(__file__), 'test-connection.html')
    with open(html_path, 'r', encoding='utf-8') as f:
        html_content = f.read()
    return HttpResponse(html_content, content_type='text/html')
