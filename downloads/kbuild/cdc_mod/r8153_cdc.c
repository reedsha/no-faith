#include <linux/module.h>
#include <linux/netdevice.h>
#include <linux/mii.h>
#include <linux/usb.h>
#include <linux/usb/cdc.h>
#include <linux/usb/usbnet.h>

static const struct driver_info r8153_cdc_info = {
	.description = "RTL8153 CDC Ethernet Device",
	.flags = FLAG_ETHER | FLAG_POINTTOPOINT,
	.bind = usbnet_cdc_bind,
	.unbind = usbnet_cdc_unbind,
	.status = usbnet_cdc_status,
	.manage_power = usbnet_manage_power,
};

static const struct usb_device_id products[] = {
	{
		USB_DEVICE_AND_INTERFACE_INFO(0x0bda, 0x8153,
			USB_CLASS_COMM, USB_CDC_SUBCLASS_ETHERNET, USB_CDC_PROTO_NONE),
		.driver_info = (unsigned long)&r8153_cdc_info,
	},
	{ },
};
MODULE_DEVICE_TABLE(usb, products);

static struct usb_driver r8153_cdc_driver = {
	.name = "r8153_cdc",
	.id_table = products,
	.probe = usbnet_probe,
	.disconnect = usbnet_disconnect,
	.suspend = usbnet_suspend,
	.resume = usbnet_resume,
	.reset_resume = usbnet_resume,
	.supports_autosuspend = 1,
	.disable_hub_initiated_lpm = 1,
};

module_usb_driver(r8153_cdc_driver);
MODULE_LICENSE("GPL");
