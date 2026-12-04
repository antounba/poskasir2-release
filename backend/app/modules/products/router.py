"""Products CRUD, Item Mahir, Datasheet, Quick Price, Image Upload, and Excel Import routes (`/api/products`)."""

from fastapi import APIRouter, Depends, File, Query, UploadFile, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import (
    AuthenticatedPrincipal,
    get_active_branch_id,
    get_current_user,
    require_admin,
    verify_api_key,
)
from app.modules.products.schemas import (
    DatasheetRowPayload,
    InlineUpdatePayload,
    ItemMahirPayload,
    LegacyProductPayload,
    ProductImportPayload,
    QuickPricePayload,
)
from app.modules.products.service import (
    create_item_mahir,
    create_legacy_product,
    datasheet_row_update,
    delete_product,
    get_all_products,
    get_next_item_code,
    import_items,
    inline_update,
    quick_price_update,
    update_item_mahir,
    update_legacy_product,
    upload_product_image,
)

router = APIRouter(prefix="/products", tags=["Products"], dependencies=[Depends(verify_api_key)])


@router.get("/next-code")
def route_next_code(
    tipe_item: str | None = Query(default=None),
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": {"kode_item": get_next_item_code(db, tipe_item)}}


@router.post("/upload-image")
async def route_upload_image(
    image: UploadFile = File(...),
    _: AuthenticatedPrincipal = Depends(require_admin),
):
    return await upload_product_image(image)


@router.post("/import", status_code=status.HTTP_201_CREATED)
def route_import_items(
    body: ProductImportPayload,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    count = import_items(db, body.items, branch_id, current_user)
    return {
        "success": True,
        "message": f"{count} barang berhasil diimpor.",
        "data": {"importedCount": count},
    }


@router.get("")
def route_get_all_products(
    _: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": get_all_products(db, branch_id)}


@router.post("")
def route_create_legacy_product(
    body: LegacyProductPayload,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    create_legacy_product(db, body.model_dump(), branch_id, current_user)
    return {"success": True, "message": "Produk berhasil ditambahkan!"}


@router.post("/item-mahir")
def route_create_item_mahir(
    body: ItemMahirPayload,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    kode = create_item_mahir(db, body.model_dump(), current_user)
    return {"success": True, "message": "Item Mahir berhasil disimpan!", "kode_item": kode}


@router.put("/item-mahir/{product_id}")
def route_update_item_mahir(
    product_id: int,
    body: ItemMahirPayload,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    kode = update_item_mahir(db, product_id, body.model_dump(), current_user)
    return {"success": True, "message": "Item Mahir berhasil diperbarui!", "kode_item": kode}


@router.put("/datasheet-row/{product_id}")
def route_datasheet_row(
    product_id: int,
    body: DatasheetRowPayload,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    msg = datasheet_row_update(db, product_id, body.model_dump(), branch_id, current_user)
    return {"success": True, "message": msg}


@router.put("/quick-price/{product_id}")
def route_quick_price(
    product_id: int,
    body: QuickPricePayload,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    quick_price_update(db, product_id, body.model_dump(), current_user)
    return {"success": True, "message": "Harga jual dan harga pokok berhasil disimpan ke database master!"}


@router.put("/inline-update/{product_id}")
def route_inline_update(
    product_id: int,
    body: InlineUpdatePayload,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    inline_update(db, product_id, body.model_dump())
    return {"success": True, "message": "Data berhasil diperbarui!"}


@router.put("/{product_id}")
def route_update_legacy_product(
    product_id: int,
    body: LegacyProductPayload,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    update_legacy_product(db, product_id, body.model_dump(), current_user)
    return {"success": True, "message": "Produk berhasil diperbarui!"}


@router.delete("/{product_id}")
def route_delete_product(
    product_id: int,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    delete_product(db, product_id, current_user)
    return {"success": True, "message": "Produk berhasil dihapus!"}
