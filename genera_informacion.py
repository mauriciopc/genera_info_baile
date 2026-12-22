from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException
from webdriver_manager.chrome import ChromeDriverManager
from botocore.exceptions import NoCredentialsError
from botocore.config import Config
from datetime import datetime
from dotenv import load_dotenv

import re
import locale
import tempfile
import boto3
import yaml
import os
import time
import json
import gc

load_dotenv()

PROD = os.getenv("PROD")

def inicializa_driver():

    # Configuración del navegador
    options = webdriver.ChromeOptions()
    options.add_argument("--headless=new")
    options.add_argument('--no-sandbox')
    options.add_argument('--disable-dev-shm-usage')

    if(PROD):
        options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36")
        
		# Define tamaño de ventana para evitar que se oculte contenido
        options.add_argument("--window-size=1920,1080")

        options.binary_location = "/opt/google/chrome/google-chrome"

        service = Service("/opt/chromedriver/chromedriver")
        service.command_line_args().append("--verbose")
        service.command_line_args().append("--log-path=/tmp/chromedriver.log")

        driver = webdriver.Chrome(service=service, options=options)
    else:
        driver = webdriver.Chrome(options=options)

    # Evita que una página que no responde deje colgado el script
    driver.set_page_load_timeout(60)

    return driver

# Segundos máximos de espera; si el contenido carga antes, se continúa de inmediato
ESPERA_MAXIMA = 15

class PaginaNoAccesible(Exception):
    """Facebook no mostró los eventos (login, contenido privado, otro idioma...)"""

def pide_login(driver):
    # Las páginas públicas también incluyen un formulario de login, por eso
    # solo cuenta como bloqueo cuando Facebook redirige a otra dirección
    return re.search(r"facebook\.com/(login|checkpoint)", driver.current_url) is not None

def existe_pestana(driver, texto):
    return bool(driver.find_elements(By.XPATH, f"//a[.//span[text()='{texto}']]"))

def estado_pagina(driver):
    """Regresa el estado de la página de eventos, o False si aún no carga"""
    if pide_login(driver):
        return "login"
    if existe_pestana(driver, "Próximos"):
        return "con_eventos"
    if existe_pestana(driver, "Pasados"):
        return "sin_eventos"
    if existe_pestana(driver, "Upcoming") or existe_pestana(driver, "Past"):
        return "otro_idioma"
    if driver.find_elements(By.XPATH, "//*[contains(text(), 'Este contenido no está disponible')]"):
        return "no_disponible"
    return False

def espera_estado(driver):
    try:
        estado = WebDriverWait(driver, ESPERA_MAXIMA).until(estado_pagina)
        if estado == "sin_eventos":
            # Se confirma, por si la pestaña "Próximos" tarda un poco más
            time.sleep(1)
            estado = estado_pagina(driver) or estado
        return estado
    except TimeoutException:
        return "desconocido"

def espera_enlaces(driver, xpath):
    """Espera a que haya enlaces y a que su cantidad deje de cambiar"""
    anterior = -1
    limite = time.time() + ESPERA_MAXIMA
    while time.time() < limite:
        cantidad = len(driver.find_elements(By.XPATH, xpath))
        if cantidad and cantidad == anterior:
            break
        anterior = cantidad
        time.sleep(1)
    return driver.find_elements(By.XPATH, xpath)

def espera_evento(driver):
    """Espera a que carguen la fecha y la imagen del evento"""
    try:
        WebDriverWait(driver, ESPERA_MAXIMA).until(lambda d: pide_login(d) or (
            d.find_elements(By.XPATH, '//span[contains(text(), " a ")]')
            and d.find_elements(By.XPATH, '//img[@data-imgperflogname="profileCoverPhoto"]')))
    except TimeoutException:
        # Se continúa: los datos que falten se manejan al leerlos
        pass

    if pide_login(driver):
        raise PaginaNoAccesible("Facebook pidió iniciar sesión")

def obtiene_informacion(driver,infoUrl):

    url = infoUrl["url"]
    driver.get(url)

    #Se valida que existen eventos proximos para la pagina
    estado = espera_estado(driver)

    if estado == "sin_eventos":
        print("No hay eventos próximos para: ",url, flush=True)
        return {}

    if estado != "con_eventos":
        motivos = {
            "login": "Facebook pidió iniciar sesión",
            "no_disponible": "el contenido no está disponible (privado, restringido o eliminado)",
            "otro_idioma": "Facebook respondió en inglés y no en español",
            "desconocido": "no se reconoció el contenido o no terminó de cargar"
        }
        raise PaginaNoAccesible(motivos[estado])

    #Se incializa variable para guardar informacion de los eventos
    infoPagina = {
        "id": infoUrl["id"],
        "url": infoUrl["url"],
        "eventos": []
    }

    # Extraer los enlaces a eventos
    eventos = espera_enlaces(driver, '//a[contains(@href, "/events/") and not(contains(@href, "create"))]')

    # Eliminar duplicados
    enlaces = set()
    for evento in eventos:
        href = evento.get_attribute("href")
        if href and "/events/" in href:
            enlaces.add(href.split("?")[0])  # limpiar parámetros

    # Mostrar resultados
    print("________Eventos encontrados para",url,":_______", flush=True)
    for enlace in enlaces:
        try:
            driver.get(enlace)
            espera_evento(driver)

            try:
                # Obtener título del evento (h1 suele ser el nombre del evento)
                titulo = driver.find_element(By.XPATH, '//span[contains(@class, "html-span")]').text
            except:
                titulo = ""

            try:
                # Obtener fecha/hora (Facebook cambia a veces la estructura)
                # if(PROD):
                #     fecha = driver.find_elements(By.XPATH, '//span[contains(text(), " at")]')[0].text
                #     fecha_f = formatear_fecha_en(fecha)
                #     fecha = traducir_fecha(fecha)
                # else:
                fecha = driver.find_elements(By.XPATH, '//span[contains(text(), " a ")]')[0].text
                fecha_f = formatear_fecha_es(fecha)
            except Exception as e:
                print("Existio un problema en obtener la fecha:",e,flush=True)
                fecha = ""
                fecha_f = ""

            try:
                # Obtener domicilio
                domicilio = driver.find_element(By.XPATH, '//div[contains(@class, "x78zum5 xdt5ytf x1wsgfga x9otpla")]//div[3]//span//span').text
                print("Esto es lo que tiene el domicilio:",domicilio )
            except Exception as e:
                print("Existio un problema al obtener el domicilio,",e,flush=True)
                domicilio = ""
          
            # Obtener imagen del evento
            img = WebDriverWait(driver, 2).until(
                EC.presence_of_element_located((By.XPATH, '//img[@data-imgperflogname="profileCoverPhoto"]'))
            )

            imagen_url = img.get_attribute("src")

            print(f"🔹 Evento: {titulo}",flush=True)
            print(f"📅 Fecha: {fecha}",flush=True)
            print(f"📅 Fecha Formateada: {fecha_f}",flush=True)
            print(f"🚗 Domicilio: {domicilio}",flush=True)
            print(f"📷 Img: {imagen_url}",flush=True)
            print(f"🔗 Link: {enlace}\n",flush=True)

            #Se genera variable en donde se guarda la info del evento
            evento = {
                "link":enlace,
                "titulo":titulo,
                "fecha":fecha,
                "fecha_f":fecha_f,
                "domicilio": domicilio,
                "img":imagen_url
            }

            # Se reivsa que no existan eventos repetidos
            if infoPagina["eventos"]:
                listaEventos = [p["titulo"] for p in infoPagina["eventos"]]

                if evento["titulo"] in listaEventos:
                    continue

            
            #Se guarda en el hash que contendra la informacion de todos los eventos de la pagina
            infoPagina["eventos"].append(evento)
        except Exception as e:
            print(f"⚠️ Error en {enlace}: {e}")
        
    return infoPagina

def subir_archivo_a_s3(nombre_local, nombre_remoto):

    config = Config(
        retries={"max_attempts": 5},
        connect_timeout=30,
        read_timeout=60
    )
    
    try:
        AWS_ACCESS_KEY = os.getenv("AWS_ACCESS_KEY_ID")
        AWS_SECRET_KEY = os.getenv("AWS_SECRET_ACCESS_KEY")
        BUCKET_NAME = os.getenv("BUCKET_NAME")

        s3 = boto3.client('s3',
                          aws_access_key_id=AWS_ACCESS_KEY,
                          aws_secret_access_key=AWS_SECRET_KEY)

        s3.upload_file(nombre_local, BUCKET_NAME, nombre_remoto)
        print(f"✅ Archivo '{nombre_local}' subido como '{nombre_remoto}' en el bucket '{BUCKET_NAME}'")
    except FileNotFoundError:
        print("❌ El archivo no se encontró.")
    except NoCredentialsError:
        print("❌ No se encontraron las credenciales de AWS.")

def formatear_fecha_en(fecha_str):
    # Establecer el locale en inglés para que reconozca el mes en inglés
    try:
        locale.setlocale(locale.LC_TIME, 'en_US.UTF-8')
    except locale.Error:
        locale.setlocale(locale.LC_TIME, 'C')  # Opción alternativa en algunos sistemas

    # Extraer solo la parte de la fecha antes de "at"
    fecha_solamente = fecha_str.split(" at")[0].strip()

    # Parsear el string al objeto datetime
    fecha = datetime.strptime(fecha_solamente, "%A, %B %d, %Y")

    # Retornar la fecha en el formato deseado
    return fecha.strftime("%d/%m/%Y")

def formatear_fecha_es(fecha_str):
    # Normaliza espacios invisibles
    fecha_str = fecha_str.replace('\u202f', ' ')  # narrow no-break space

    # Extraer solo: "2 de julio de 2025"
    match = re.search(r'\b\d{1,2}\s+de\s+\w+\s+de\s+\d{4}\b', fecha_str)
    if not match:
        raise ValueError("❌ No se pudo extraer la parte de la fecha")

    solo_fecha = match.group(0)

    # Intentar establecer locale español
    try:
        locale.setlocale(locale.LC_TIME, 'es_MX.UTF-8')
    except locale.Error:
        try:
            locale.setlocale(locale.LC_TIME, 'es_ES.UTF-8')
        except:
            locale.setlocale(locale.LC_TIME, '')

    # Parsear sin el día de la semana
    fecha_dt = datetime.strptime(solo_fecha, "%d de %B de %Y")

    return fecha_dt.strftime("%d/%m/%Y")


def traducir_fecha(fecha_str):
    # Establecer locale en inglés para poder parsear
    try:
        locale.setlocale(locale.LC_TIME, 'en_US.UTF-8')
    except locale.Error:
        locale.setlocale(locale.LC_TIME, 'C')

    # Quitar cualquier texto después del primer "at HH:MM", incluyendo rangos como "– 2:30 AM CST"
    match = re.search(r"^(.*? at [0-9]{1,2}:[0-9]{2}\s?[APMapm\.]{2,4})", fecha_str)
    if not match:
        raise ValueError("No se pudo interpretar la fecha")

    fecha_limpia = match.group(1)

    # Convertir a datetime
    fecha_dt = datetime.strptime(fecha_limpia, "%A, %B %d, %Y at %I:%M %p")

    # Traducciones
    dias = {
        "Monday": "Lunes", "Tuesday": "Martes", "Wednesday": "Miércoles",
        "Thursday": "Jueves", "Friday": "Viernes", "Saturday": "Sábado", "Sunday": "Domingo"
    }
    meses = {
        "January": "Enero", "February": "Febrero", "March": "Marzo",
        "April": "Abril", "May": "Mayo", "June": "Junio", "July": "Julio",
        "August": "Agosto", "September": "Septiembre", "October": "Octubre",
        "November": "Noviembre", "December": "Diciembre"
    }

    # Obtener partes
    dia_en = fecha_dt.strftime("%A")
    mes_en = fecha_dt.strftime("%B")
    hora_es = fecha_dt.strftime("%H:%M")

    return f"{dias[dia_en]}, {fecha_dt.day} de {meses[mes_en]} de {fecha_dt.year} a las {hora_es} hrs"

# Archivo de configuración con el id y la URL de cada página
ARCHIVO_PAGINAS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "paginas.yaml")

def carga_paginas(ruta):
    with open(ruta, encoding="utf-8-sig") as archivo:
        config = yaml.safe_load(archivo)

    paginas = config.get("paginas") if isinstance(config, dict) else None
    if not isinstance(paginas, list) or not paginas:
        raise SystemExit(f"❌ No hay páginas configuradas en {ruta}")

    ids = set()
    for pagina in paginas:
        if not isinstance(pagina, dict) or pagina.get("id") is None or not pagina.get("url"):
            raise SystemExit(f"❌ Cada página necesita id y url, revisa: {pagina}")
        if pagina["id"] in ids:
            raise SystemExit(f"❌ El id {pagina['id']} está repetido en {ruta}")
        ids.add(pagina["id"])

    return paginas

urls = carga_paginas(ARCHIVO_PAGINAS)

infoPaginas=[]

print("valor de prod",PROD)

paginasConError=[]

for infoUrl in urls:
    driver = None
    try:
        #Se inicializa driver que controlara la navegacion 
        driver = inicializa_driver()
        infPagunaAux = obtiene_informacion(driver,infoUrl)
        if(infPagunaAux):
            infoPaginas.append(infPagunaAux)
    except Exception as e:
        # Si una página falla se registra y se continúa con las demás
        motivo = str(e) if isinstance(e, PaginaNoAccesible) else f"{type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}"
        print(f"⚠️ No se pudo revisar {infoUrl['url']}: {motivo}", flush=True)
        paginasConError.append((infoUrl, motivo))
    finally:
        #Se cierra driver
        if driver:
            try:
                driver.quit()
            except Exception as e:
                print(f"⚠️ Error al cerrar el navegador: {e}", flush=True)
        gc.collect()
    # Pausa entre páginas para no saturar a Facebook
    time.sleep(5)

totalEventos = sum(len(pagina["eventos"]) for pagina in infoPaginas)

print("________Resumen:_______", flush=True)
print(f"Páginas revisadas: {len(urls)} | con error: {len(paginasConError)} | eventos: {totalEventos}", flush=True)
for infoUrl, motivo in paginasConError:
    print(f"  - id {infoUrl['id']}: {motivo}", flush=True)

nombre_archivo = "info_paginas.json"

if totalEventos == 0:
    print("⚠️ No se obtuvo ningún evento: se conserva el archivo anterior y no se sube nada a S3", flush=True)
else:
    try:
        with open(nombre_archivo, "w") as archivo:
            json.dump(infoPaginas, archivo, indent=4)
        subir_archivo_a_s3(nombre_archivo,nombre_archivo)
    except Exception as e:
        print(f"❌ Error al guardar archivo: {e}")
