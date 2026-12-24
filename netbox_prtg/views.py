"""
Views for NetBox PRTG plugin.

Provides device/VM tab views and settings page.
"""

import logging

from dcim.models import Device
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views import View
from netbox.views import generic
from utilities.views import ViewTab, register_model_view
from virtualization.models import VirtualMachine

from .forms import PRTGSettingsForm
from .prtg_client import RedactFilter, get_client, redact

logger = logging.getLogger(__name__)
logger.addFilter(RedactFilter())

# Tab order on object pages; override with PLUGINS_CONFIG["netbox_prtg"]["tab_weight"]
TAB_WEIGHT = settings.PLUGINS_CONFIG.get("netbox_prtg", {}).get("tab_weight", 9006)


def get_vc_info(device):
    """
    Get virtual chassis info for a device.

    Returns:
        tuple: (vc_name, vc_master, is_vc_member) or (None, None, False)
    """
    if not device.virtual_chassis:
        return None, None, False

    vc = device.virtual_chassis
    vc_name = vc.name
    vc_master = vc.master

    return vc_name, vc_master, True


def get_prtg_lookup_name(device):
    """
    Get the name to use for PRTG lookup.

    For VC members, returns the VC name. Otherwise returns device name.
    """
    vc_name, _, is_vc_member = get_vc_info(device)
    if is_vc_member and vc_name:
        return vc_name
    return device.name


def get_export_info(device):
    """
    Get device name and host for PRTG export.

    For VC members, returns VC name and master's IP.

    Returns:
        tuple: (name, host, is_vc, vc_master)
    """
    vc_name, vc_master, is_vc_member = get_vc_info(device)

    if is_vc_member and vc_name:
        # Use VC name
        name = vc_name

        # Use master's IP if available
        if vc_master:
            if vc_master.primary_ip4:
                host = str(vc_master.primary_ip4.address.ip)
            elif vc_master.primary_ip6:
                host = str(vc_master.primary_ip6.address.ip)
            else:
                host = vc_name
        else:
            # No master set, use VC name as host
            host = vc_name

        return name, host, True, vc_master
    else:
        # Regular device
        if device.primary_ip4:
            host = str(device.primary_ip4.address.ip)
        elif device.primary_ip6:
            host = str(device.primary_ip6.address.ip)
        else:
            host = device.name

        return device.name, host, False, None


def resolve_prtg_device(client, prtg_device_id, lookup_name):
    """
    Find the PRTG device for an object.

    A pinned prtg_device_id is checked against PRTG first. If PRTG no longer
    has that device, fall back to a name search and return the stale ID so
    the tab can say so. Returns (prtg_device or None, stale_id or None).
    """
    if prtg_device_id:
        device = client.get_device_by_id(prtg_device_id)
        if device and "error" in device:
            # PRTG unreachable: trust the pinned ID rather than report "not found"
            return {"objid": prtg_device_id, "name": lookup_name, "cached": False}, None
        if device:
            return device, None
        return client.find_device_by_hostname(lookup_name), prtg_device_id
    return client.find_device_by_hostname(lookup_name), None


@register_model_view(Device, name="prtg_monitoring", path="prtg")
class DevicePRTGView(generic.ObjectView):
    """Display PRTG monitoring status for a device."""

    queryset = Device.objects.all()
    template_name = "netbox_prtg/device_tab.html"
    tab = ViewTab(
        label="PRTG",
        weight=TAB_WEIGHT,
        permission="dcim.view_device",
        hide_if_empty=False,
    )

    def get(self, request, pk):
        device = Device.objects.select_related(
            "virtual_chassis", "virtual_chassis__master", "primary_ip4", "primary_ip6"
        ).get(pk=pk)
        context = {
            "object": device,
            "tab": self.tab,
        }

        # Get PRTG client
        client = get_client()
        if not client:
            context["error"] = "PRTG not configured. Configure the plugin in NetBox settings."
            return render(request, self.template_name, context)

        # Get VC info for context
        vc_name, vc_master, is_vc_member = get_vc_info(device)
        if is_vc_member:
            context["is_vc_member"] = True
            context["vc_name"] = vc_name
            context["vc_master"] = vc_master

        # Determine lookup name (VC name for members, device name otherwise)
        lookup_name = get_prtg_lookup_name(device)

        # Check if device has a custom prtg_device_id
        prtg_device_id = None
        if hasattr(device, "custom_field_data") and device.custom_field_data:
            prtg_device_id = device.custom_field_data.get("prtg_device_id")

        prtg_device, stale_id = resolve_prtg_device(client, prtg_device_id, lookup_name)
        context["stale_device_id"] = stale_id

        if not prtg_device:
            context["not_found"] = True
            context["search_term"] = lookup_name
            # Add export info for the export button
            export_name, export_host, _, _ = get_export_info(device)
            context["export_name"] = export_name
            context["export_host"] = export_host
            return render(request, self.template_name, context)

        # Get sensor summary
        device_id = prtg_device.get("objid")
        summary = client.get_device_summary(device_id)

        context.update(
            {
                "prtg_device": prtg_device,
                "summary": summary,
                "prtg_url": client.base_url,
                "prtg_device_url": client.get_device_url(device_id),
                "cached": prtg_device.get("cached", False),
            }
        )

        return render(request, self.template_name, context)


@register_model_view(VirtualMachine, name="prtg_monitoring", path="prtg")
class VMPRTGView(generic.ObjectView):
    """Display PRTG monitoring status for a virtual machine."""

    queryset = VirtualMachine.objects.all()
    template_name = "netbox_prtg/device_tab.html"
    tab = ViewTab(
        label="PRTG",
        weight=TAB_WEIGHT,
        permission="virtualization.view_virtualmachine",
        hide_if_empty=False,
    )

    def get(self, request, pk):
        vm = VirtualMachine.objects.get(pk=pk)
        context = {
            "object": vm,
            "tab": self.tab,
            "is_vm": True,
        }

        # Get PRTG client
        client = get_client()
        if not client:
            context["error"] = "PRTG not configured. Configure the plugin in NetBox settings."
            return render(request, self.template_name, context)

        # Check if VM has a custom prtg_device_id
        prtg_device_id = None
        if hasattr(vm, "custom_field_data") and vm.custom_field_data:
            prtg_device_id = vm.custom_field_data.get("prtg_device_id")

        prtg_device, stale_id = resolve_prtg_device(client, prtg_device_id, vm.name)
        context["stale_device_id"] = stale_id

        if not prtg_device:
            context["not_found"] = True
            context["search_term"] = vm.name
            # Add export info for the export button
            context["export_name"] = vm.name
            if vm.primary_ip4:
                context["export_host"] = str(vm.primary_ip4.address.ip)
            elif vm.primary_ip6:
                context["export_host"] = str(vm.primary_ip6.address.ip)
            else:
                context["export_host"] = vm.name
            return render(request, self.template_name, context)

        # Get sensor summary
        device_id = prtg_device.get("objid")
        summary = client.get_device_summary(device_id)

        context.update(
            {
                "prtg_device": prtg_device,
                "summary": summary,
                "prtg_url": client.base_url,
                "prtg_device_url": client.get_device_url(device_id),
                "cached": prtg_device.get("cached", False),
            }
        )

        return render(request, self.template_name, context)


class PRTGSettingsView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """Display PRTG plugin settings."""

    permission_required = "netbox_prtg.configure_prtg"
    template_name = "netbox_prtg/settings.html"

    def get(self, request):
        config = settings.PLUGINS_CONFIG.get("netbox_prtg", {})
        form = PRTGSettingsForm(initial=config)

        # Test connection if configured
        connection_status = None
        client = get_client()
        if client:
            result = client.test_connection()
            if result.get("success"):
                connection_status = {
                    "success": True,
                    "message": result.get("message", "Connected"),
                    "version": result.get("version"),
                }
            else:
                connection_status = {
                    "success": False,
                    "message": result.get("error", "Connection failed"),
                }

        context = {
            "form": form,
            "config": config,
            "connection_status": connection_status,
            "configured": bool(config.get("prtg_url") and config.get("prtg_api_token")),
        }

        return render(request, self.template_name, context)


class TestConnectionView(generic.ObjectView):
    """Test PRTG connection endpoint."""

    queryset = Device.objects.none()

    def get(self, request):
        from django.http import JsonResponse

        client = get_client()
        if not client:
            return JsonResponse(
                {
                    "success": False,
                    "error": "PRTG not configured",
                }
            )

        result = client.test_connection()
        return JsonResponse(result)


class ExportDeviceView(LoginRequiredMixin, View):
    """Export a device to PRTG."""

    def post(self, request, pk):
        try:
            # Determine if this is a Device or VM based on request path
            is_vm = "export-vm" in request.path

            if is_vm:
                obj = VirtualMachine.objects.select_related(
                    "primary_ip4",
                    "primary_ip6",
                    "platform",
                ).get(pk=pk)
                obj_type = "VM"
                # VMs don't have virtual chassis
                name = obj.name
                if obj.primary_ip4:
                    host = str(obj.primary_ip4.address.ip)
                elif obj.primary_ip6:
                    host = str(obj.primary_ip6.address.ip)
                else:
                    host = obj.name
            else:
                obj = Device.objects.select_related(
                    "virtual_chassis",
                    "virtual_chassis__master",
                    "virtual_chassis__master__primary_ip4",
                    "virtual_chassis__master__primary_ip6",
                    "primary_ip4",
                    "primary_ip6",
                    "device_type__manufacturer",
                ).get(pk=pk)
                obj_type = "Device"
                # Use get_export_info for proper VC handling
                name, host, is_vc, vc_master = get_export_info(obj)
                if is_vc:
                    obj_type = "Virtual Chassis"

            client = get_client()
            if not client:
                return JsonResponse(
                    {
                        "success": False,
                        "error": "PRTG not configured",
                    }
                )

            # Get tags from the NetBox object to export to PRTG
            try:
                tags = [tag.name for tag in obj.tags.all()]
            except Exception:
                tags = []

            # Get manufacturer name for icon matching
            manufacturer = None
            try:
                if hasattr(obj, "device_type") and obj.device_type:
                    manufacturer = obj.device_type.manufacturer.name
            except Exception:
                pass

            # Export to PRTG
            result = client.export_device_from_netbox(
                name=name,
                host=host,
                tags=tags,
                manufacturer=manufacturer,
            )

            if result.get("success"):
                logger.info(f"Exported {obj_type} '{name}' to PRTG")
            else:
                logger.warning(f"Failed to export {obj_type} '{name}' to PRTG: {result.get('error')}")

            return JsonResponse(result)

        except Exception as e:
            logger.error(f"Export to PRTG failed: {e}")
            return JsonResponse({"success": False, "error": redact(e)})


class SyncView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """PRTG <-> NetBox: device diff and prtg_device_id/status changes to review and apply. Never writes to PRTG."""

    permission_required = "dcim.view_device"
    template_name = "netbox_prtg/sync.html"

    def get(self, request):
        from .sync import build, options

        try:
            plan = build(refresh=bool(request.GET.get("refresh")))
        except Exception as e:
            logger.exception("PRTG sync plan failed")
            return render(request, self.template_name, {"error": redact(e)})
        user = request.user
        can_change = user.has_perm("dcim.change_device") or user.has_perm("virtualization.change_virtualmachine")
        return render(
            request,
            self.template_name,
            {"plan": plan, "options": options(), "can_change": can_change},
        )

    def post(self, request):
        from .sync import apply

        selected = set(request.POST.getlist("row"))
        fingerprints = {k: request.POST.get(f"fp:{k}", "") for k in selected}
        result = apply(selected, fingerprints, request.user)
        messages.success(
            request,
            f"Updated status on {len(result['status'])}, prtg_device_id on {len(result['prtg_id'])}, "
            f"skipped {len(result['skipped'])}.",
        )
        for row, reason in result["skipped"]:
            messages.warning(request, f"Skipped {row}: {reason}")
        return redirect("plugins:netbox_prtg:sync")
