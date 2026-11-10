# -*- coding: utf-8 -*-

import logging

from odoo import fields, models
from odoo.fields import Command

from .transfer_rpc import id_list, m2o_id

_logger = logging.getLogger(__name__)

INVOICE_MOVE_TYPES = {'out_invoice', 'out_refund', 'in_invoice', 'in_refund'}
JOURNAL_TYPE_BY_MOVE = {
    'out_invoice': 'sale',
    'out_refund': 'sale',
    'in_invoice': 'purchase',
    'in_refund': 'purchase',
    'entry': 'general',
}
ACCOUNT_TYPE_BY_LABEL = {
    'receivable': 'asset_receivable',
    'payable': 'liability_payable',
    'bank and cash': 'asset_cash',
    'current assets': 'asset_current',
    'non-current assets': 'asset_non_current',
    'prepayments': 'asset_prepayments',
    'fixed assets': 'asset_fixed',
    'current liabilities': 'liability_current',
    'non-current liabilities': 'liability_non_current',
    'equity': 'equity',
    'current year earnings': 'equity_unaffected',
    'income': 'income',
    'other income': 'income_other',
    'expenses': 'expense',
    'cost of revenue': 'expense_direct_cost',
    'depreciation': 'expense_depreciation',
    'off-balance sheet': 'off_balance',
}
SKIP_INVOICE_DISPLAY = {'payment_term', 'tax', 'rounding', 'cogs', 'epd', 'discount'}


class SygmetivTransferMixin(models.AbstractModel):
    _name = 'sygmetiv.transfer.mixin'
    _description = 'Data Transfer Import'

    def _begin_runtime(self, client):
        self.ensure_one()
        bucket = getattr(self.env.cr, 'syg_transfer_runtime', None)
        if bucket is None:
            bucket = {}
            self.env.cr.syg_transfer_runtime = bucket
        maps = {}
        for item in self.env['sygmetiv.transfer.map'].search([('source_id', '=', self.id)]):
            maps[(item.remote_model, item.remote_id)] = (item.local_model, item.local_res_id)
        bucket[self.id] = {
            'client': client,
            'cache': {},
            'maps': maps,
            'masters': {},
        }

    def _runtime(self):
        self.ensure_one()
        return self.env.cr.syg_transfer_runtime[self.id]

    def _progress(self, message):
        _logger.info('Data transfer %s: %s', self.db_name, message)
        self.write({'last_summary': message})
        self._commit_progress()

    def _log(self, level, remote_model, remote_id, message):
        text = (message or '')[:4000]
        self.env['sygmetiv.transfer.log'].create({
            'source_id': self.id,
            'level': level,
            'remote_model': remote_model,
            'remote_id': remote_id or 0,
            'message': text,
        })

    def _stat(self, counts, model):
        return counts.setdefault(model, {'created': 0, 'skipped': 0, 'failed': 0})

    def _count_master(self, model):
        masters = self._runtime()['masters']
        masters[model] = masters.get(model, 0) + 1

    def _model(self, model_name):
        return self.env[model_name].with_company(self.company_id).sudo().with_context(
            tracking_disable=True,
            mail_create_nosubscribe=True,
            mail_notrack=True,
            mail_create_nolog=True,
        )

    def _writable(self, model_name, vals):
        fields_map = self.env[model_name]._fields
        clean = {}
        for key, value in vals.items():
            field = fields_map.get(key)
            if not field or value is None:
                continue
            if field.type in ('one2many', 'many2many'):
                clean[key] = value
                continue
            if field.compute and not field.store and not field.inverse:
                continue
            clean[key] = value
        return clean

    def _uom_field(self, model_name):
        fields_map = self.env[model_name]._fields
        if 'product_uom_id' in fields_map:
            return 'product_uom_id'
        return 'product_uom'

    def _iter_batches(self, model, domain):
        client = self._runtime()['client']
        offset = 0
        remaining = self.limit_records or 0
        while True:
            if self.limit_records and remaining <= 0:
                break
            limit = self.batch_size
            if self.limit_records:
                limit = min(limit, remaining)
            ids = client.search(model, domain, offset=offset, limit=limit)
            if not ids:
                break
            yield ids
            offset += len(ids)
            if self.limit_records:
                remaining -= len(ids)
            if len(ids) < limit:
                break

    def _date_domain(self, field_name, kind='datetime'):
        domain = []
        if self.date_from:
            start = fields.Date.to_string(self.date_from)
            if kind == 'datetime':
                start += ' 00:00:00'
            domain.append((field_name, '>=', start))
        if self.date_to:
            end = fields.Date.to_string(self.date_to)
            if kind == 'datetime':
                end += ' 23:59:59'
            domain.append((field_name, '<=', end))
        return domain

    def _cache_rows(self, model, rows):
        cache = self._runtime()['cache']
        for row in rows:
            if row.get('id'):
                cache[(model, row['id'])] = row

    def _read_one(self, model, remote_id):
        remote_id = m2o_id(remote_id)
        if not remote_id:
            return {}
        cache = self._runtime()['cache']
        key = (model, remote_id)
        if key in cache:
            return cache[key]
        rows = self._runtime()['client'].read(model, [remote_id])
        row = rows[0] if rows else {}
        cache[key] = row
        return row

    def _read_flexible(self, models_to_try, remote_id):
        remote_id = m2o_id(remote_id)
        if not remote_id:
            return {}
        cache = self._runtime()['cache']
        for model in models_to_try:
            if (model, remote_id) in cache:
                return cache[(model, remote_id)]
        client = self._runtime()['client']
        for model in models_to_try:
            try:
                rows = client.read(model, [remote_id])
            except Exception:
                continue
            if rows:
                cache[(model, remote_id)] = rows[0]
                return rows[0]
        return {}

    def _mapped_record(self, remote_model, remote_id, local_model=None):
        local_model = local_model or remote_model
        remote_id = m2o_id(remote_id)
        if not remote_id:
            return self.env[local_model]
        found = self._runtime()['maps'].get((remote_model, remote_id))
        if not found:
            return self.env[local_model]
        model_name, res_id = found
        if model_name not in self.env:
            return self.env[local_model]
        record = self.env[model_name].browse(res_id).exists()
        if not record:
            self._runtime()['maps'].pop((remote_model, remote_id), None)
            return self.env[local_model]
        return record

    def _remember(self, remote_model, remote_id, record):
        remote_id = m2o_id(remote_id)
        if not remote_id or not record:
            return record
        self._runtime()['maps'][(remote_model, remote_id)] = (record._name, record.id)
        Map = self.env['sygmetiv.transfer.map']
        existing = Map.search([
            ('source_id', '=', self.id),
            ('remote_model', '=', remote_model),
            ('remote_id', '=', remote_id),
        ], limit=1)
        vals = {
            'source_id': self.id,
            'remote_model': remote_model,
            'remote_id': remote_id,
            'local_model': record._name,
            'local_res_id': record.id,
        }
        if existing:
            existing.write(vals)
        else:
            Map.create(vals)
        return record

    def _find_by_name(self, model_name, remote_name):
        if not remote_name or remote_name == '/':
            return self.env[model_name]
        domain = [('name', '=', remote_name)]
        if 'company_id' in self.env[model_name]._fields:
            domain.append(('company_id', 'in', [False, self.company_id.id]))
        return self._model(model_name).search(domain, limit=1)

    def _keep_name(self, record, remote_name):
        if not remote_name or remote_name == '/' or record.name == remote_name:
            return
        try:
            with self.env.cr.savepoint():
                record.write({'name': remote_name})
        except Exception as error:
            self._log(
                'warning', record._name, 0,
                f'Could not keep number {remote_name} on {record.display_name}: {error}',
            )

    def _label(self, value):
        if isinstance(value, (list, tuple)) and len(value) > 1 and isinstance(value[1], str):
            return value[1]
        return ''

    # ------------------------------------------------------------------
    # Masters
    # ------------------------------------------------------------------

    def _ensure_country(self, value):
        remote_id = m2o_id(value)
        if not remote_id:
            return self.env['res.country']
        mapped = self._mapped_record('res.country', remote_id)
        if mapped:
            return mapped
        data = self._read_one('res.country', remote_id)
        code = data.get('code')
        country = self.env['res.country'].search([('code', '=', code)], limit=1) if code else self.env['res.country']
        if country:
            self._remember('res.country', remote_id, country)
        return country

    def _ensure_partner(self, value, stack=None):
        remote_id = m2o_id(value)
        if not remote_id:
            return self.env['res.partner']
        mapped = self._mapped_record('res.partner', remote_id)
        if mapped:
            return mapped
        stack = stack or set()
        if remote_id in stack:
            return self.env['res.partner']
        stack.add(remote_id)
        data = self._read_one('res.partner', remote_id)
        if not data:
            self._log('warning', 'res.partner', remote_id, 'Partner could not be read from the old database.')
            return self.env['res.partner']
        partner = self.env['res.partner']
        vat = data.get('vat')
        email = data.get('email')
        ref = data.get('ref')
        name = data.get('name') or self._label(value) or 'Imported partner'
        Partner = self._model('res.partner')
        if vat:
            partner = Partner.search([('vat', '=', vat)], limit=1)
        if not partner and email:
            partner = Partner.search([('email', '=', email)], limit=1)
        if not partner and ref:
            partner = Partner.search([('ref', '=', ref)], limit=1)
        if not partner and name:
            matches = Partner.search([('name', '=', name)])
            if len(matches) == 1:
                partner = matches
        if partner:
            self._remember('res.partner', remote_id, partner)
            return partner
        parent = self.env['res.partner']
        parent_id = m2o_id(data.get('parent_id'))
        if parent_id and parent_id != remote_id:
            parent = self._ensure_partner(parent_id, stack)
        country = self._ensure_country(data.get('country_id'))
        customer_rank = data.get('customer_rank')
        if customer_rank in (None, False) and data.get('customer'):
            customer_rank = 1
        supplier_rank = data.get('supplier_rank')
        if supplier_rank in (None, False) and data.get('supplier'):
            supplier_rank = 1
        vals = self._writable('res.partner', {
            'name': name,
            'email': email or False,
            'phone': data.get('phone') or False,
            'mobile': data.get('mobile') or False,
            'vat': vat or False,
            'ref': ref or False,
            'website': data.get('website') or False,
            'street': data.get('street') or False,
            'street2': data.get('street2') or False,
            'city': data.get('city') or False,
            'zip': data.get('zip') or False,
            'comment': data.get('comment') or False,
            'is_company': bool(data.get('is_company')),
            'company_id': self.company_id.id,
            'customer_rank': customer_rank or 0,
            'supplier_rank': supplier_rank or 0,
            'country_id': country.id if country else False,
            'parent_id': parent.id if parent else False,
        })
        lang = data.get('lang')
        if lang and 'lang' in self.env['res.partner']._fields:
            if self.env['res.lang'].search_count([('code', '=', lang), ('active', '=', True)]):
                vals['lang'] = lang
        partner = self._model('res.partner').create(vals)
        self._count_master('res.partner')
        self._remember('res.partner', remote_id, partner)
        return partner

    def _product_type_vals(self, data):
        detailed = data.get('detailed_type') or data.get('type') or 'consu'
        if isinstance(detailed, (list, tuple)):
            detailed = detailed[0]
        vals = {}
        template_fields = self.env['product.template']._fields
        if detailed in ('product', 'storable'):
            vals['type'] = 'consu' if 'is_storable' in template_fields else 'product'
            if 'is_storable' in template_fields:
                vals['is_storable'] = True
        elif detailed == 'service':
            vals['type'] = 'service'
        elif detailed == 'combo' and 'combo' in self._selection_values('product.template', 'type'):
            vals['type'] = 'combo'
        else:
            vals['type'] = 'consu' if 'is_storable' in template_fields else detailed
        tracking = data.get('tracking') or 'none'
        if tracking in self._selection_values('product.template', 'tracking'):
            vals['tracking'] = tracking
        return vals

    def _selection_values(self, model_name, field_name):
        field = self.env[model_name]._fields.get(field_name)
        if not field or not field.selection:
            return set()
        selection = field.selection
        if callable(selection):
            selection = selection(self.env[model_name])
        return {item[0] for item in selection}

    def _ensure_category(self, value):
        if not value:
            return self.env['product.category']
        remote_id = m2o_id(value)
        mapped = self._mapped_record('product.category', remote_id) if remote_id else self.env['product.category']
        if mapped:
            return mapped
        data = self._read_one('product.category', remote_id) if remote_id else {}
        name = data.get('name') or self._label(value)
        complete = data.get('complete_name') or name
        category = self.env['product.category']
        if complete and 'complete_name' in self.env['product.category']._fields:
            category = self.env['product.category'].search([('complete_name', '=', complete)], limit=1)
        if not category and name:
            category = self.env['product.category'].search([('name', '=', name)], limit=1)
        if not category and name:
            category = self._model('product.category').create({'name': name})
        if category and remote_id:
            self._remember('product.category', remote_id, category)
        return category

    def _ensure_product(self, value):
        remote_id = m2o_id(value)
        if not remote_id:
            return self.env['product.product']
        mapped = self._mapped_record('product.product', remote_id)
        if mapped:
            return mapped
        data = self._read_one('product.product', remote_id)
        if not data:
            self._log('warning', 'product.product', remote_id, 'Product could not be read from the old database.')
            return self.env['product.product']
        name = data.get('name') or self._label(value) or 'Imported product'
        code = data.get('default_code') or False
        barcode = data.get('barcode') or False
        Product = self._model('product.product')
        product = Product.browse()
        if code:
            product = Product.search([('default_code', '=', code)], limit=1)
        if not product and barcode:
            product = Product.search([('barcode', '=', barcode)], limit=1)
        if not product and not code and not barcode:
            matches = Product.search([('name', '=', name)])
            if len(matches) == 1:
                product = matches
        if product:
            self._remember('product.product', remote_id, product)
            return product
        if barcode and Product.search_count([('barcode', '=', barcode)]):
            self._log('warning', 'product.product', remote_id, f'Barcode {barcode} is already used. It was left empty.')
            barcode = False
        category = self._ensure_category(data.get('categ_id'))
        vals = {
            'name': name,
            'list_price': data.get('list_price') or 0.0,
            'standard_price': data.get('standard_price') or 0.0,
            'sale_ok': data.get('sale_ok') if data.get('sale_ok') is not None else True,
            'purchase_ok': data.get('purchase_ok') if data.get('purchase_ok') is not None else True,
        }
        if code:
            vals['default_code'] = code
        if barcode:
            vals['barcode'] = barcode
        if category:
            vals['categ_id'] = category.id
        if 'company_id' in self.env['product.template']._fields:
            vals['company_id'] = self.company_id.id
        vals = self._writable('product.template', vals)
        vals.update(self._product_type_vals(data))
        template = self._model('product.template').create(vals)
        product = template.product_variant_id or template.product_variant_ids[:1]
        if not product:
            raise ValueError(f'Product {name} did not create a variant.')
        self._count_master('product.product')
        self._remember('product.product', remote_id, product)
        return product

    def _match_uom(self, value, product=None):
        remote_id = m2o_id(value)
        if remote_id:
            mapped = self._mapped_record('uom.uom', remote_id, 'uom.uom')
            if mapped:
                return mapped
            data = self._read_flexible(('uom.uom', 'product.uom'), remote_id)
            name = data.get('name') or self._label(value)
            if name:
                uom = self.env['uom.uom'].search([('name', '=', name)], limit=1)
                if uom:
                    self._remember('uom.uom', remote_id, uom)
                    return uom
        if product and 'uom_id' in product._fields:
            return product.uom_id
        return self.env['uom.uom']

    def _ensure_account(self, value):
        remote_id = m2o_id(value)
        if not remote_id:
            return self.env['account.account']
        mapped = self._mapped_record('account.account', remote_id)
        if mapped:
            return mapped
        data = self._read_one('account.account', remote_id)
        code = data.get('code')
        if isinstance(code, (list, tuple)):
            code = code[1] if len(code) > 1 else False
        name = data.get('name') or self._label(value) or code
        account = self.env['account.account']
        if code:
            domain = [('code', '=', code)]
            if 'company_ids' in self.env['account.account']._fields:
                domain.append(('company_ids', 'in', self.company_id.id))
            elif 'company_id' in self.env['account.account']._fields:
                domain.append(('company_id', '=', self.company_id.id))
            account = self._model('account.account').search(domain, limit=1)
        if account:
            self._remember('account.account', remote_id, account)
            return account
        if not code:
            self._log('warning', 'account.account', remote_id, 'Account has no code and was skipped.')
            return self.env['account.account']
        account_type = data.get('account_type')
        if isinstance(account_type, (list, tuple)):
            account_type = account_type[0]
        allowed = self._selection_values('account.account', 'account_type')
        if account_type not in allowed:
            account_type = self._guess_account_type(data)
        if account_type not in allowed:
            account_type = 'asset_current' if 'asset_current' in allowed else next(iter(allowed), False)
        vals = {
            'code': code,
            'name': name or code,
            'account_type': account_type,
        }
        if account_type in ('asset_receivable', 'liability_payable'):
            vals['reconcile'] = True
        elif 'reconcile' in data:
            vals['reconcile'] = bool(data.get('reconcile'))
        if 'company_ids' in self.env['account.account']._fields:
            vals['company_ids'] = [Command.set([self.company_id.id])]
        elif 'company_id' in self.env['account.account']._fields:
            vals['company_id'] = self.company_id.id
        account = self._model('account.account').create(self._writable('account.account', vals))
        self._count_master('account.account')
        self._remember('account.account', remote_id, account)
        return account

    def _guess_account_type(self, data):
        label = self._label(data.get('user_type_id')) or data.get('internal_group') or ''
        key = str(label).strip().lower()
        for name, account_type in ACCOUNT_TYPE_BY_LABEL.items():
            if name in key:
                return account_type
        return False

    def _ensure_journal(self, value, move_type='entry'):
        remote_id = m2o_id(value)
        expected = JOURNAL_TYPE_BY_MOVE.get(move_type, 'general')
        Journal = self._model('account.journal')

        def usable(journal):
            return bool(journal) and (move_type == 'entry' or journal.type == expected)

        if remote_id:
            mapped = self._mapped_record('account.journal', remote_id)
            if usable(mapped):
                return mapped
            data = self._read_one('account.journal', remote_id)
            code = data.get('code')
            if code:
                found = Journal.search([
                    ('code', '=', code),
                    ('company_id', '=', self.company_id.id),
                ], limit=1)
                if usable(found):
                    self._remember('account.journal', remote_id, found)
                    return found
                remote_type = data.get('type') or expected
                if not found and remote_type in self._selection_values('account.journal', 'type'):
                    created = Journal.create({
                        'name': data.get('name') or code,
                        'code': str(code)[:5],
                        'type': remote_type,
                        'company_id': self.company_id.id,
                    })
                    self._count_master('account.journal')
                    self._remember('account.journal', remote_id, created)
                    if usable(created):
                        return created
        return Journal.search([
            ('type', '=', expected),
            ('company_id', '=', self.company_id.id),
        ], limit=1)

    def _ensure_tax(self, remote_id):
        remote_id = m2o_id(remote_id)
        if not remote_id:
            return self.env['account.tax']
        mapped = self._mapped_record('account.tax', remote_id)
        if mapped:
            return mapped
        data = self._read_one('account.tax', remote_id)
        if not data:
            return self.env['account.tax']
        if data.get('amount_type') == 'group':
            self._log('warning', 'account.tax', remote_id, f"Tax group {data.get('name')} was skipped.")
            return self.env['account.tax']
        name = data.get('name') or 'Imported tax'
        amount = data.get('amount') or 0.0
        use = data.get('type_tax_use') or 'sale'
        if use not in self._selection_values('account.tax', 'type_tax_use'):
            use = 'sale'
        tax = self._model('account.tax').search([
            ('name', '=', name),
            ('amount', '=', amount),
            ('type_tax_use', '=', use),
            ('company_id', '=', self.company_id.id),
        ], limit=1)
        if not tax:
            group = self._model('account.tax.group').search([
                ('company_id', '=', self.company_id.id),
            ], limit=1) or self._model('account.tax.group').search([], limit=1)
            amount_type = data.get('amount_type') or 'percent'
            if amount_type not in self._selection_values('account.tax', 'amount_type'):
                amount_type = 'percent'
            vals = {
                'name': name,
                'amount': amount,
                'amount_type': amount_type,
                'type_tax_use': use,
                'company_id': self.company_id.id,
            }
            if group:
                vals['tax_group_id'] = group.id
            if 'price_include' in self.env['account.tax']._fields and data.get('price_include') is not None:
                vals['price_include'] = bool(data.get('price_include'))
            tax = self._model('account.tax').create(self._writable('account.tax', vals))
            self._count_master('account.tax')
        self._remember('account.tax', remote_id, tax)
        return tax

    def _ensure_taxes(self, value):
        taxes = self.env['account.tax']
        for remote_id in id_list(value):
            tax = self._ensure_tax(remote_id)
            if tax:
                taxes |= tax
        return taxes

    def _currency_from_value(self, value):
        if not value:
            return self.env['res.currency']
        label = self._label(value)
        code = label.split(' ')[0].strip() if label else ''
        if not code:
            data = self._read_one('res.currency', value)
            code = data.get('name') or ''
        if not code:
            return self.env['res.currency']
        currency = self.env['res.currency'].with_context(active_test=False).search([('name', '=', code)], limit=1)
        if currency and not currency.active:
            currency.active = True
        if not currency:
            self._log('warning', 'res.currency', m2o_id(value), f'Currency {code} is not in this database.')
        return currency

    def _ensure_location(self, value):
        remote_id = m2o_id(value)
        if not remote_id:
            return self.env['stock.location']
        mapped = self._mapped_record('stock.location', remote_id)
        if mapped:
            return mapped
        label = self._label(value)
        location = self._find_location(label) if label else self.env['stock.location']
        if location:
            self._remember('stock.location', remote_id, location)
            return location
        data = self._read_one('stock.location', remote_id)
        complete = data.get('complete_name') or label
        location = self._find_location(complete)
        if location:
            self._remember('stock.location', remote_id, location)
            return location
        usage = data.get('usage') or 'internal'
        parent = self.env['stock.location']
        if data.get('location_id'):
            parent = self._ensure_location(data.get('location_id'))
        if not parent:
            parent = self.env['stock.location'].search([('usage', '=', 'view')], limit=1)
        if usage not in self._selection_values('stock.location', 'usage'):
            usage = 'internal'
        location = self._model('stock.location').create(self._writable('stock.location', {
            'name': data.get('name') or label or 'Imported',
            'usage': usage,
            'location_id': parent.id if parent else False,
            'company_id': self.company_id.id if usage == 'internal' else False,
        }))
        self._remember('stock.location', remote_id, location)
        return location

    def _find_location(self, complete_name):
        if not complete_name:
            return self.env['stock.location']
        return self.env['stock.location'].sudo().search([
            ('complete_name', '=', complete_name),
            ('company_id', 'in', [False, self.company_id.id]),
        ], limit=1)

    def _ensure_picking_type(self, value):
        remote_id = m2o_id(value)
        if not remote_id:
            return self.env['stock.picking.type']
        mapped = self._mapped_record('stock.picking.type', remote_id)
        if mapped:
            return mapped
        data = self._read_one('stock.picking.type', remote_id)
        code = data.get('code') or 'incoming'
        domain = [('code', '=', code), ('company_id', '=', self.company_id.id)]
        warehouse = self._model('stock.warehouse').search([('company_id', '=', self.company_id.id)], limit=1)
        picking_type = self.env['stock.picking.type']
        if warehouse:
            picking_type = self._model('stock.picking.type').search(
                domain + [('warehouse_id', '=', warehouse.id)], limit=1,
            )
        if not picking_type:
            picking_type = self._model('stock.picking.type').search(domain, limit=1)
        if picking_type:
            self._remember('stock.picking.type', remote_id, picking_type)
        return picking_type

    def _ensure_lot(self, value, product):
        remote_id = m2o_id(value)
        if not remote_id or 'stock.lot' not in self.env:
            return self.env['stock.lot'] if 'stock.lot' in self.env else self.env['product.product']
        mapped = self._mapped_record('stock.lot', remote_id, 'stock.lot')
        if mapped:
            return mapped
        data = self._read_flexible(('stock.lot', 'stock.production.lot'), remote_id)
        name = data.get('name') or self._label(value)
        if not name:
            return self.env['stock.lot']
        lot = self._model('stock.lot').search([
            ('name', '=', name),
            ('product_id', '=', product.id),
        ], limit=1)
        if not lot:
            if product.tracking == 'none':
                product.tracking = 'lot'
            lot = self._model('stock.lot').create({
                'name': name,
                'product_id': product.id,
                'company_id': self.company_id.id,
            })
        self._remember('stock.lot', remote_id, lot)
        return lot

    # ------------------------------------------------------------------
    # Sales
    # ------------------------------------------------------------------

    def _import_sales(self, counts):
        stat = self._stat(counts, 'sale.order')
        try:
            for batch in self._iter_batches('sale.order', self._date_domain('date_order')):
                self._import_sale_batch(batch, stat)
                self._progress(
                    f"Sales orders: {stat['created']} created, {stat['skipped']} skipped, {stat['failed']} failed."
                )
        except Exception as error:
            stat['failed'] += 1
            self._log('error', 'sale.order', 0, str(error))

    def _import_sale_batch(self, batch, stat):
        orders = self._runtime()['client'].read('sale.order', batch)
        self._cache_rows('sale.order', orders)
        line_ids = [line_id for order in orders for line_id in id_list(order.get('order_line'))]
        lines = self._runtime()['client'].read('sale.order.line', line_ids) if line_ids else []
        self._cache_rows('sale.order.line', lines)
        lines_by_order = {}
        for line in lines:
            lines_by_order.setdefault(m2o_id(line.get('order_id')), []).append(line)
        partner_ids = []
        product_ids = []
        for order in orders:
            for key in ('partner_id', 'partner_invoice_id', 'partner_shipping_id'):
                partner_id = m2o_id(order.get(key))
                if partner_id:
                    partner_ids.append(partner_id)
        for line in lines:
            product_id = m2o_id(line.get('product_id'))
            if product_id:
                product_ids.append(product_id)
        self._prefetch('res.partner', partner_ids)
        self._prefetch('product.product', product_ids)
        for order in orders:
            if order.get('state') == 'cancel' and not self.transfer_cancelled:
                stat['skipped'] += 1
                continue
            try:
                with self.env.cr.savepoint():
                    created = self._import_sale_order(order, lines_by_order.get(order.get('id'), []))
                if created:
                    stat['created'] += 1
                else:
                    stat['skipped'] += 1
            except Exception as error:
                stat['failed'] += 1
                self._log('error', 'sale.order', order.get('id'), str(error))

    def _prefetch(self, model, ids):
        pending = []
        cache = self._runtime()['cache']
        for remote_id in ids:
            if remote_id and (model, remote_id) not in cache and remote_id not in pending:
                pending.append(remote_id)
        if pending:
            self._cache_rows(model, self._runtime()['client'].read(model, pending))

    def _import_sale_order(self, order, lines):
        remote_id = order.get('id')
        if self._mapped_record('sale.order', remote_id):
            return False
        remote_name = order.get('name')
        existing = self._find_by_name('sale.order', remote_name)
        if existing:
            self._remember('sale.order', remote_id, existing)
            return False
        partner = self._ensure_partner(order.get('partner_id'))
        if not partner:
            raise ValueError(f'Sales order {remote_name or remote_id} has no customer.')
        invoice_partner = self._ensure_partner(order.get('partner_invoice_id')) or partner
        shipping_partner = self._ensure_partner(order.get('partner_shipping_id')) or partner
        currency = self._currency_from_value(order.get('currency_id'))
        commands = []
        for line in lines:
            commands.extend(self._sale_line_commands(line))
        if not commands:
            raise ValueError(f'Sales order {remote_name or remote_id} has no lines that can be copied.')
        note = order.get('note') or ''
        marker = f"Imported from {remote_name or remote_id} (state in old database: {order.get('state')})."
        note = f'{note}\n{marker}'.strip() if note else marker
        vals = {
            'partner_id': partner.id,
            'partner_invoice_id': invoice_partner.id,
            'partner_shipping_id': shipping_partner.id,
            'client_order_ref': order.get('client_order_ref') or False,
            'origin': order.get('origin') or False,
            'note': note,
            'company_id': self.company_id.id,
            'order_line': commands,
        }
        if order.get('date_order'):
            vals['date_order'] = order['date_order']
        if currency:
            vals['currency_id'] = currency.id
        vals = self._writable('sale.order', vals)
        record = self._model('sale.order').create(vals)
        self._sync_sale_prices(record, lines)
        self._keep_name(record, remote_name)
        self._remember('sale.order', remote_id, record)
        if self.confirm_sale_orders and order.get('state') in ('sale', 'done'):
            record.action_confirm()
            if not self.validate_pickings and 'picking_ids' in record._fields:
                generated = record.picking_ids.filtered(lambda picking: picking.state not in ('done', 'cancel'))
                if generated:
                    generated.action_cancel()
            self._sync_sale_prices(record, lines)
        return True

    def _sync_sale_prices(self, order, lines):
        remote_lines = [
            line for line in lines
            if line.get('display_type') not in ('line_section', 'line_note') and m2o_id(line.get('product_id'))
        ]
        local_lines = order.order_line.filtered(lambda line: not line.display_type)
        for remote_line, local_line in zip(remote_lines, local_lines):
            vals = {
                'price_unit': remote_line.get('price_unit') or 0.0,
                'product_uom_qty': remote_line.get('product_uom_qty') or 0.0,
            }
            if 'discount' in local_line._fields:
                vals['discount'] = remote_line.get('discount') or 0.0
            local_line.write(vals)

    def _sale_line_commands(self, line):
        display = line.get('display_type')
        if display in ('line_section', 'line_note'):
            return [Command.create({'display_type': display, 'name': line.get('name') or '', 'sequence': line.get('sequence') or 10})]
        product = self._ensure_product(line.get('product_id'))
        if not product:
            return []
        uom = self._match_uom(line.get('product_uom_id') or line.get('product_uom'), product)
        vals = {
            'product_id': product.id,
            'name': line.get('name') or product.display_name,
            'product_uom_qty': line.get('product_uom_qty') or 0.0,
            'price_unit': line.get('price_unit') or 0.0,
            'discount': line.get('discount') or 0.0,
            'sequence': line.get('sequence') or 10,
        }
        if uom:
            vals[self._uom_field('sale.order.line')] = uom.id
        taxes = self._ensure_taxes(line.get('tax_ids') if line.get('tax_ids') else line.get('tax_id'))
        if taxes:
            tax_field = 'tax_ids' if 'tax_ids' in self.env['sale.order.line']._fields else 'tax_id'
            vals[tax_field] = [Command.set(taxes.ids)]
        return [Command.create(self._writable('sale.order.line', vals))]

    # ------------------------------------------------------------------
    # Inventory
    # ------------------------------------------------------------------

    def _import_pickings(self, counts):
        stat = self._stat(counts, 'stock.picking')
        try:
            for batch in self._iter_batches('stock.picking', self._date_domain('scheduled_date')):
                pickings = self._runtime()['client'].read('stock.picking', batch)
                move_ids = [
                    move_id
                    for picking in pickings
                    for move_id in id_list(picking.get('move_ids') or picking.get('move_lines'))
                ]
                moves = self._runtime()['client'].read('stock.move', move_ids) if move_ids else []
                self._cache_rows('stock.move', moves)
                moves_by_picking = {}
                for move in moves:
                    moves_by_picking.setdefault(m2o_id(move.get('picking_id')), []).append(move)
                for picking in pickings:
                    if picking.get('state') == 'cancel' and not self.transfer_cancelled:
                        stat['skipped'] += 1
                        continue
                    try:
                        with self.env.cr.savepoint():
                            created = self._import_picking(picking, moves_by_picking.get(picking.get('id'), []))
                        if created:
                            stat['created'] += 1
                        else:
                            stat['skipped'] += 1
                    except Exception as error:
                        stat['failed'] += 1
                        self._log('error', 'stock.picking', picking.get('id'), str(error))
                self._progress(
                    f"Stock transfers: {stat['created']} created, {stat['skipped']} skipped, {stat['failed']} failed."
                )
        except Exception as error:
            stat['failed'] += 1
            self._log('error', 'stock.picking', 0, str(error))

    def _import_picking(self, picking, moves):
        remote_id = picking.get('id')
        if self._mapped_record('stock.picking', remote_id):
            return False
        remote_name = picking.get('name')
        existing = self._find_by_name('stock.picking', remote_name)
        if existing:
            self._remember('stock.picking', remote_id, existing)
            return False
        picking_type = self._ensure_picking_type(picking.get('picking_type_id'))
        if not picking_type:
            raise ValueError(f'Transfer {remote_name or remote_id} has no matching operation type.')
        location = self._ensure_location(picking.get('location_id')) or picking_type.default_location_src_id
        location_dest = self._ensure_location(picking.get('location_dest_id')) or picking_type.default_location_dest_id
        if not location or not location_dest:
            raise ValueError(f'Transfer {remote_name or remote_id} has no source or destination location.')
        partner = self._ensure_partner(picking.get('partner_id'))
        commands = []
        for move in moves:
            command = self._picking_move_command(move, location, location_dest)
            if command:
                commands.append(command)
        if not commands:
            raise ValueError(f'Transfer {remote_name or remote_id} has no moves that can be copied.')
        note = picking.get('note') or ''
        marker = f"Imported from {remote_name or remote_id} (state in old database: {picking.get('state')})."
        note = f'{note}\n{marker}'.strip() if note else marker
        move_field = 'move_ids'
        move_field_def = self.env['stock.picking']._fields.get('move_ids')
        if (
            move_field_def
            and move_field_def.compute
            and not move_field_def.inverse
            and 'move_ids_without_package' in self.env['stock.picking']._fields
        ):
            move_field = 'move_ids_without_package'
        vals = self._writable('stock.picking', {
            'picking_type_id': picking_type.id,
            'partner_id': partner.id if partner else False,
            'location_id': location.id,
            'location_dest_id': location_dest.id,
            'origin': picking.get('origin') or remote_name,
            'scheduled_date': picking.get('scheduled_date') or picking.get('date') or False,
            'note': note,
            'company_id': self.company_id.id,
            move_field: commands,
        })
        record = self._model('stock.picking').create(vals)
        self._keep_name(record, remote_name)
        self._remember('stock.picking', remote_id, record)
        if self.validate_pickings and picking.get('state') == 'done':
            self._validate_picking(record)
        return True

    def _picking_move_command(self, move, location, location_dest):
        product = self._ensure_product(move.get('product_id'))
        if not product:
            return False
        src = self._ensure_location(move.get('location_id')) or location
        dest = self._ensure_location(move.get('location_dest_id')) or location_dest
        uom = self._match_uom(move.get('product_uom_id') or move.get('product_uom'), product)
        qty = move.get('product_uom_qty')
        if qty in (None, False):
            qty = move.get('product_qty') or 0.0
        vals = {
            'name': move.get('name') or product.display_name,
            'product_id': product.id,
            'product_uom_qty': qty or 0.0,
            'location_id': src.id,
            'location_dest_id': dest.id,
            'company_id': self.company_id.id,
        }
        if uom:
            vals[self._uom_field('stock.move')] = uom.id
        return Command.create(self._writable('stock.move', vals))

    def _validate_picking(self, picking):
        for move in picking.move_ids:
            qty = move.product_uom_qty
            if 'quantity' in move._fields:
                move.quantity = qty
            elif 'quantity_done' in move._fields:
                move.quantity_done = qty
        result = picking.button_validate()
        if isinstance(result, dict):
            self._log(
                'warning', 'stock.picking', 0,
                f'{picking.display_name} needs a manual validation step (a wizard was returned).',
            )

    def _import_quants(self, counts):
        stat = self._stat(counts, 'stock.quant')
        totals = {}
        try:
            batches = self._quant_batches()
        except Exception as error:
            stat['failed'] += 1
            self._log('error', 'stock.quant', 0, str(error))
            return
        for batch in batches:
            quants = self._runtime()['client'].read('stock.quant', batch)
            for quant in quants:
                if quant.get('package_id') or quant.get('owner_id'):
                    stat['skipped'] += 1
                    self._log(
                        'warning', 'stock.quant', quant.get('id'),
                        'Packaged or owner stock was skipped.',
                    )
                    continue
                try:
                    with self.env.cr.savepoint():
                        location = self._ensure_location(quant.get('location_id'))
                        if not location or location.usage != 'internal':
                            continue
                        product_id = m2o_id(quant.get('product_id'))
                        lot_id = m2o_id(quant.get('lot_id')) or 0
                        key = (product_id, location.id, lot_id)
                        totals[key] = totals.get(key, 0.0) + (quant.get('quantity') or quant.get('qty') or 0.0)
                except Exception as error:
                    stat['failed'] += 1
                    self._log('error', 'stock.quant', quant.get('id'), str(error))
        for (product_remote_id, location_id, lot_remote_id), qty in totals.items():
            try:
                with self.env.cr.savepoint():
                    product = self._ensure_product(product_remote_id)
                    location = self.env['stock.location'].browse(location_id).exists()
                    if not product or not location:
                        raise ValueError('Product or internal location is missing.')
                    self._prepare_storable(product)
                    lot = self._ensure_lot(lot_remote_id, product) if lot_remote_id else False
                    changed = self._set_on_hand(product, location, qty, lot)
                if changed:
                    stat['created'] += 1
                else:
                    stat['skipped'] += 1
            except Exception as error:
                stat['failed'] += 1
                self._log('error', 'stock.quant', product_remote_id, str(error))
        self._progress(
            f"On-hand quantities: {stat['created']} updated, {stat['skipped']} unchanged, {stat['failed']} failed."
        )

    def _quant_batches(self):
        try:
            return list(self._iter_batches('stock.quant', [('quantity', '!=', 0)]))
        except Exception as error:
            if 'quantity' not in str(error).lower():
                raise
            self._log('info', 'stock.quant', 0, 'Reading stock with the qty field from the old database.')
            return list(self._iter_batches('stock.quant', [('qty', '!=', 0)]))

    def _prepare_storable(self, product):
        template = product.product_tmpl_id
        if 'is_storable' in template._fields and not template.is_storable and template.type != 'service':
            template.is_storable = True

    def _set_on_hand(self, product, location, qty, lot):
        Quant = self._model('stock.quant')
        domain = [
            ('product_id', '=', product.id),
            ('location_id', '=', location.id),
            ('lot_id', '=', lot.id if lot else False),
        ]
        current = sum(Quant.search(domain).mapped('quantity'))
        delta = qty - current
        if abs(delta) < 0.0000001:
            return False
        kwargs = {'lot_id': lot} if lot else {}
        Quant._update_available_quantity(product, location, delta, **kwargs)
        return True

    # ------------------------------------------------------------------
    # Accounting
    # ------------------------------------------------------------------

    def _import_moves(self, counts):
        stat = self._stat(counts, 'account.move')
        try:
            for batch in self._iter_batches('account.move', self._date_domain('date', kind='date')):
                moves = self._runtime()['client'].read('account.move', batch)
                line_ids = [line_id for move in moves for line_id in id_list(move.get('line_ids'))]
                lines = self._runtime()['client'].read('account.move.line', line_ids) if line_ids else []
                self._cache_rows('account.move.line', lines)
                lines_by_move = {}
                for line in lines:
                    lines_by_move.setdefault(m2o_id(line.get('move_id')), []).append(line)
                for move in moves:
                    if move.get('state') == 'cancel' and not self.transfer_cancelled:
                        stat['skipped'] += 1
                        continue
                    try:
                        with self.env.cr.savepoint():
                            created = self._import_move(move, lines_by_move.get(move.get('id'), []))
                        if created:
                            stat['created'] += 1
                        else:
                            stat['skipped'] += 1
                    except Exception as error:
                        stat['failed'] += 1
                        self._log('error', 'account.move', move.get('id'), str(error))
                self._progress(
                    f"Journal entries: {stat['created']} created, {stat['skipped']} skipped, {stat['failed']} failed."
                )
        except Exception as error:
            stat['failed'] += 1
            self._log('error', 'account.move', 0, str(error))

    def _import_move(self, move, lines):
        remote_id = move.get('id')
        if self._mapped_record('account.move', remote_id):
            return False
        remote_name = move.get('name')
        existing = self._find_by_name('account.move', remote_name)
        if existing:
            self._remember('account.move', remote_id, existing)
            return False
        move_type = move.get('move_type') or 'entry'
        if move_type not in self._selection_values('account.move', 'move_type'):
            move_type = 'entry'
        journal = self._ensure_journal(move.get('journal_id'), move_type)
        if not journal:
            raise ValueError(f'Journal entry {remote_name or remote_id} has no journal.')
        partner = self._ensure_partner(move.get('partner_id'))
        if move_type in INVOICE_MOVE_TYPES and not partner:
            raise ValueError(f'Invoice {remote_name or remote_id} has no partner.')
        currency = self._currency_from_value(move.get('currency_id'))
        invoice_commands = self._invoice_line_commands(lines) if move_type in INVOICE_MOVE_TYPES else []
        vals = {
            'move_type': move_type,
            'journal_id': journal.id,
            'date': move.get('date') or move.get('invoice_date') or fields.Date.context_today(self),
            'ref': self._move_ref(move),
            'company_id': self.company_id.id,
        }
        if partner:
            vals['partner_id'] = partner.id
        if currency:
            vals['currency_id'] = currency.id
        if move.get('invoice_origin'):
            vals['invoice_origin'] = move.get('invoice_origin')
        if move.get('invoice_date') or move_type in INVOICE_MOVE_TYPES:
            vals['invoice_date'] = move.get('invoice_date') or vals['date']
        if move.get('payment_reference') and 'payment_reference' in self.env['account.move']._fields:
            vals['payment_reference'] = move.get('payment_reference')
        narration = move.get('narration') or ''
        marker = f"Imported from {remote_name or remote_id} (state in old database: {move.get('state')})."
        vals['narration'] = f'{narration}\n{marker}'.strip() if narration else marker
        if invoice_commands:
            vals['invoice_line_ids'] = invoice_commands
        else:
            entry_commands = self._entry_line_commands(lines, currency or self.company_id.currency_id)
            if not entry_commands:
                raise ValueError(f'Journal entry {remote_name or remote_id} has no lines that can be copied.')
            vals['line_ids'] = entry_commands
        record = self._model('account.move').create(self._writable('account.move', vals))
        if invoice_commands:
            self._sync_invoice_prices(record, lines)
        self._keep_name(record, remote_name)
        self._remember('account.move', remote_id, record)
        if self.post_account_moves and move.get('state') == 'posted':
            record.action_post()
            self._keep_name(record, remote_name)
        return True

    def _sync_invoice_prices(self, move, lines):
        remote_lines = []
        for line in lines:
            display = line.get('display_type')
            if display in ('line_section', 'line_note',) or display in SKIP_INVOICE_DISPLAY or line.get('tax_line_id'):
                continue
            if display not in (False, None, 'product'):
                continue
            if not (line.get('quantity') or line.get('price_unit') or line.get('product_id')):
                continue
            remote_lines.append(line)
        local_lines = move.invoice_line_ids.filtered(
            lambda line: line.display_type in ('product', False)
        )
        for remote_line, local_line in zip(remote_lines, local_lines):
            vals = {
                'quantity': remote_line.get('quantity') or 0.0,
                'price_unit': remote_line.get('price_unit') or 0.0,
            }
            if 'discount' in local_line._fields:
                vals['discount'] = remote_line.get('discount') or 0.0
            local_line.write(vals)

    def _move_ref(self, move):
        ref = move.get('ref') or ''
        remote_name = move.get('name') or ''
        if remote_name and remote_name != '/':
            marker = f'Old: {remote_name}'
            if marker not in ref:
                ref = f'{ref} {marker}'.strip() if ref else marker
        return ref or False

    def _invoice_line_commands(self, lines):
        commands = []
        Line = self.env['account.move.line']
        for line in lines:
            display = line.get('display_type')
            if display in ('line_section', 'line_note'):
                commands.append(Command.create({'display_type': display, 'name': line.get('name') or ''}))
                continue
            if display in SKIP_INVOICE_DISPLAY or line.get('tax_line_id'):
                continue
            if display not in (False, None, 'product'):
                continue
            account = self._ensure_account(line.get('account_id'))
            product = self._ensure_product(line.get('product_id')) if line.get('product_id') else self.env['product.product']
            if not account and not product:
                continue
            vals = {
                'name': line.get('name') or (product.display_name if product else '/'),
                'quantity': line.get('quantity') or 0.0,
                'price_unit': line.get('price_unit') or 0.0,
                'discount': line.get('discount') or 0.0,
            }
            if account:
                vals['account_id'] = account.id
            if product:
                vals['product_id'] = product.id
            partner = self._ensure_partner(line.get('partner_id'))
            if partner:
                vals['partner_id'] = partner.id
            taxes = self._ensure_taxes(line.get('tax_ids'))
            if taxes and 'tax_ids' in Line._fields:
                vals['tax_ids'] = [Command.set(taxes.ids)]
            uom = self._match_uom(line.get('product_uom_id'), product) if product else self.env['uom.uom']
            if uom and self._uom_field('account.move.line') in Line._fields:
                vals[self._uom_field('account.move.line')] = uom.id
            commands.append(Command.create(self._writable('account.move.line', vals)))
        return commands

    def _entry_line_commands(self, lines, currency):
        prepared = []
        for line in lines:
            display = line.get('display_type')
            if display in ('line_section', 'line_note'):
                prepared.append({
                    'display_type': display,
                    'name': line.get('name') or '',
                    'debit': 0.0,
                    'credit': 0.0,
                })
                continue
            if display in SKIP_INVOICE_DISPLAY:
                continue
            account = self._ensure_account(line.get('account_id'))
            if not account:
                continue
            debit = currency.round(line.get('debit') or 0.0) if currency else (line.get('debit') or 0.0)
            credit = currency.round(line.get('credit') or 0.0) if currency else (line.get('credit') or 0.0)
            vals = {
                'account_id': account.id,
                'name': line.get('name') or '/',
                'debit': debit,
                'credit': credit,
            }
            partner = self._ensure_partner(line.get('partner_id'))
            if partner:
                vals['partner_id'] = partner.id
            line_currency = self._currency_from_value(line.get('currency_id'))
            if line_currency:
                vals['currency_id'] = line_currency.id
                vals['amount_currency'] = line.get('amount_currency') or 0.0
            prepared.append(vals)
        amounts = [line for line in prepared if not line.get('display_type')]
        self._balance_entry(amounts, currency)
        return [Command.create(self._writable('account.move.line', vals)) for vals in prepared]

    def _balance_entry(self, lines, currency):
        if not lines:
            return
        debit = sum(line['debit'] for line in lines)
        credit = sum(line['credit'] for line in lines)
        diff = currency.round(debit - credit) if currency else round(debit - credit, 2)
        if not diff or abs(diff) > 0.05:
            return
        target = max(lines, key=lambda line: line['debit'] + line['credit'])
        if diff > 0:
            target['credit'] = (currency.round(target['credit'] + diff) if currency else target['credit'] + diff)
        else:
            target['debit'] = (currency.round(target['debit'] - diff) if currency else target['debit'] - diff)
