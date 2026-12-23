# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The COM interfaces of UI Automation that uia.py calls, declared by hand.

The usual way, `comtypes.client.GetModule('UIAutomationCore.dll')`, writes generated Python modules
into comtypes' own folder: in the installed program that is the install folder. Importing
`comtypes.client` alone already creates that folder. So this module uses `comtypes` itself only and
never `comtypes.client` (tests/test_accessibility.py checks it), and nothing is generated or written.

A COM interface is a table of functions found by position, so SLOTS names every function up to the
last one we call, in the order of the Windows type library; tests/fixtures/uia_slots.json is that
order as read from UIAutomationCore.dll on Windows Server 2022, and the test compares the two.
"""
import atexit
import sys

CUIAUTOMATION8 = '{E22AD333-B25F-460C-83D0-0581107395C9}'

# interface: (its id, the interface it extends, its functions in order)
SLOTS = {
    'IUIAutomationElement': ('{D22108AA-8AC5-49A5-837B-37BBB3D7591E}', 'IUnknown', (
        'SetFocus', 'GetRuntimeId', 'FindFirst', 'FindAll', 'FindFirstBuildCache',
        'FindAllBuildCache', 'BuildUpdatedCache', 'GetCurrentPropertyValue',
        'GetCurrentPropertyValueEx', 'GetCachedPropertyValue', 'GetCachedPropertyValueEx',
        'GetCurrentPatternAs', 'GetCachedPatternAs', 'GetCurrentPattern', 'GetCachedPattern',
        'GetCachedParent', 'GetCachedChildren', 'CurrentProcessId', 'CurrentControlType',
        'CurrentLocalizedControlType', 'CurrentName', 'CurrentAcceleratorKey', 'CurrentAccessKey',
        'CurrentHasKeyboardFocus', 'CurrentIsKeyboardFocusable', 'CurrentIsEnabled',
        'CurrentAutomationId', 'CurrentClassName', 'CurrentHelpText', 'CurrentCulture',
        'CurrentIsControlElement', 'CurrentIsContentElement', 'CurrentIsPassword')),
    'IUIAutomationTextRange': ('{A543CC6A-F4AE-494B-8239-C814481187A8}', 'IUnknown', (
        'Clone', 'Compare', 'CompareEndpoints', 'ExpandToEnclosingUnit', 'FindAttribute',
        'FindText', 'GetAttributeValue', 'GetBoundingRectangles', 'GetEnclosingElement', 'GetText',
        'Move', 'MoveEndpointByUnit', 'MoveEndpointByRange', 'Select')),
    'IUIAutomationTextRangeArray': ('{CE4AE76A-E717-4C98-81EA-47371D028EB6}', 'IUnknown', (
        'Length', 'GetElement')),
    'IUIAutomationTextPattern': ('{32EBA289-3583-42C9-9C59-3B6D9A1E9B6A}', 'IUnknown', (
        'RangeFromPoint', 'RangeFromChild', 'GetSelection', 'GetVisibleRanges', 'DocumentRange')),
    'IUIAutomationValuePattern': ('{A94CD8B1-0844-4CD6-9D2D-640537AB39E9}', 'IUnknown', (
        'SetValue', 'CurrentValue', 'CurrentIsReadOnly')),
    # IUIAutomation2 comes behind it, so this one is complete
    'IUIAutomation': ('{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}', 'IUnknown', (
        'CompareElements', 'CompareRuntimeIds', 'GetRootElement', 'ElementFromHandle',
        'ElementFromPoint', 'GetFocusedElement', 'GetRootElementBuildCache',
        'ElementFromHandleBuildCache', 'ElementFromPointBuildCache', 'GetFocusedElementBuildCache',
        'CreateTreeWalker', 'ControlViewWalker', 'ContentViewWalker', 'RawViewWalker',
        'RawViewCondition', 'ControlViewCondition', 'ContentViewCondition', 'CreateCacheRequest',
        'CreateTrueCondition', 'CreateFalseCondition', 'CreatePropertyCondition',
        'CreatePropertyConditionEx', 'CreateAndCondition', 'CreateAndConditionFromArray',
        'CreateAndConditionFromNativeArray', 'CreateOrCondition', 'CreateOrConditionFromArray',
        'CreateOrConditionFromNativeArray', 'CreateNotCondition', 'AddAutomationEventHandler',
        'RemoveAutomationEventHandler', 'AddPropertyChangedEventHandlerNativeArray',
        'AddPropertyChangedEventHandler', 'RemovePropertyChangedEventHandler',
        'AddStructureChangedEventHandler', 'RemoveStructureChangedEventHandler',
        'AddFocusChangedEventHandler', 'RemoveFocusChangedEventHandler', 'RemoveAllEventHandlers',
        'IntNativeArrayToSafeArray', 'IntSafeArrayToNativeArray', 'RectToVariant', 'VariantToRect',
        'SafeArrayToRectNativeArray', 'CreateProxyFactoryEntry', 'ProxyFactoryMapping',
        'GetPropertyProgrammaticName', 'GetPatternProgrammaticName',
        'PollForPotentialSupportedPatterns', 'PollForPotentialSupportedProperties',
        'CheckNotSupported', 'ReservedNotSupportedValue', 'ReservedMixedAttributeValue',
        'ElementFromIAccessible', 'ElementFromIAccessibleBuildCache')),
    # a property that can be set has two functions: read, write
    'IUIAutomation2': ('{34723AFF-0C9D-49D0-9896-7AB52DF8CD8A}', 'IUIAutomation', (
        'AutoSetFocus', 'AutoSetFocus', 'ConnectionTimeout', 'ConnectionTimeout',
        'TransactionTimeout', 'TransactionTimeout')),
}


def load():
    """(comtypes, {name: interface}). Initialises COM for the calling thread, which has to be one of
    our own, with the threading model Microsoft asks of a UI Automation client."""
    imported = 'comtypes' in sys.modules
    before = getattr(sys, 'coinit_flags', None)
    sys.coinit_flags = 0                    # COINIT_MULTITHREADED; comtypes reads it at the import
    try:
        import comtypes
    finally:
        if before is None:
            del sys.coinit_flags
        else:
            sys.coinit_flags = before
    if imported:
        # Only the first import initialises COM, and only for its own thread: this is a later one
        # (the setting was switched off and on again).
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
    # comtypes' own exit handler undoes that on the MAIN thread, which belongs to Qt and never did it.
    # Ours only tells comtypes to release nothing any more.
    atexit.unregister(comtypes._shutdown)
    atexit.register(comtypes._shutdown, lambda: None)
    return comtypes, _declare(comtypes)


def _declare(com):
    from ctypes import HRESULT, POINTER, c_int, c_ulong
    made = {'IUnknown': com.IUnknown}
    for name, (iid, base, _slots) in SLOTS.items():
        made[name] = type(name, (made[base],), {'_iid_': com.GUID(iid), '_case_insensitive_': False})
    element, text_range = made['IUIAutomationElement'], made['IUIAutomationTextRange']

    def method(name, *arguments, returns=None):
        spec = [(['in'], kind) for kind in arguments]
        if returns is not None:
            spec.append((['out', 'retval'], POINTER(returns)))
        return com.COMMETHOD([], HRESULT, name, *spec)

    def reads(name, kind):
        return com.COMMETHOD(['propget'], HRESULT, name, (['out', 'retval'], POINTER(kind)))

    def writes(name, kind):
        return com.COMMETHOD(['propput'], HRESULT, name, (['in'], kind))

    called = {
        'IUIAutomationElement': {
            'GetCurrentPattern': [method('GetCurrentPattern', c_int, returns=POINTER(com.IUnknown))],
            'CurrentProcessId': [reads('CurrentProcessId', c_int)],
            'CurrentControlType': [reads('CurrentControlType', c_int)],
            'CurrentClassName': [reads('CurrentClassName', com.BSTR)],
            'CurrentIsPassword': [reads('CurrentIsPassword', c_int)]},
        'IUIAutomationTextRange': {
            'Clone': [method('Clone', returns=POINTER(text_range))],
            'CompareEndpoints': [method('CompareEndpoints', c_int, POINTER(text_range), c_int,
                                        returns=c_int)],
            'FindText': [method('FindText', com.BSTR, c_int, c_int, returns=POINTER(text_range))],
            'GetText': [method('GetText', c_int, returns=com.BSTR)],
            'Move': [method('Move', c_int, c_int, returns=c_int)],
            'MoveEndpointByUnit': [method('MoveEndpointByUnit', c_int, c_int, c_int, returns=c_int)],
            'MoveEndpointByRange': [method('MoveEndpointByRange', c_int, POINTER(text_range), c_int)],
            'Select': [method('Select')]},
        'IUIAutomationTextRangeArray': {
            'Length': [reads('Length', c_int)],
            'GetElement': [method('GetElement', c_int, returns=POINTER(text_range))]},
        'IUIAutomationTextPattern': {
            'GetSelection': [method('GetSelection',
                                    returns=POINTER(made['IUIAutomationTextRangeArray']))],
            'DocumentRange': [reads('DocumentRange', POINTER(text_range))]},
        'IUIAutomationValuePattern': {
            'CurrentIsReadOnly': [reads('CurrentIsReadOnly', c_int)]},
        'IUIAutomation': {
            'CompareElements': [method('CompareElements', POINTER(element), POINTER(element),
                                       returns=c_int)],
            'GetFocusedElement': [method('GetFocusedElement', returns=POINTER(element))]},
        'IUIAutomation2': {
            'AutoSetFocus': [reads('AutoSetFocus', c_int), writes('AutoSetFocus', c_int)],
            'ConnectionTimeout': [reads('ConnectionTimeout', c_ulong),
                                  writes('ConnectionTimeout', c_ulong)],
            'TransactionTimeout': [reads('TransactionTimeout', c_ulong),
                                   writes('TransactionTimeout', c_ulong)]},
    }
    for name, (_iid, _base, slots) in SLOTS.items():        # a base before what extends it
        mine = called[name]
        made[name]._methods_ = [
            mine[slot].pop(0) if mine.get(slot) else com.STDMETHOD(HRESULT, f'_not_called_{slot}')
            for slot in slots]
    return made
