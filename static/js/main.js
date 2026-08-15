// JavaScript for Tab switching, confirmations, and general client-side behaviors

document.addEventListener('DOMContentLoaded', () => {
    // Tab switching for subject contents view
    const tabItems = document.querySelectorAll('.tab-item');
    const contentCards = document.querySelectorAll('.content-card[data-type]');

    if (tabItems.length > 0) {
        tabItems.forEach(tab => {
            tab.addEventListener('click', () => {
                const targetType = tab.getAttribute('data-tab');

                tabItems.forEach(t => t.classList.remove('active'));
                tab.classList.add('active');

                contentCards.forEach(card => {
                    const cardType = card.getAttribute('data-type');
                    if (targetType === 'all' || cardType === targetType) {
                        card.style.display = 'flex';
                    } else {
                        card.style.display = 'none';
                    }
                });
            });
        });
    }

    // Confirmation on administrative delete actions
    const deleteButtons = document.querySelectorAll('.btn-delete-confirm, .confirm-delete');
    deleteButtons.forEach(btn => {
        btn.addEventListener('click', (e) => {
            const message = btn.getAttribute('data-confirm') || 'آیا از حذف این مورد اطمینان دارید؟';
            if (!confirm(message)) {
                e.preventDefault();
            }
        });
    });

    // Toggle custom URL / Upload file fields in Content Add Form
    const sourceTypeSelect = document.getElementById('source_type');
    const fileGroup = document.getElementById('group_file_upload');
    const urlGroup = document.getElementById('group_url_input');

    if (sourceTypeSelect && fileGroup && urlGroup) {
        const updateSourceFields = () => {
            if (sourceTypeSelect.value === 'url') {
                fileGroup.style.display = 'none';
                urlGroup.style.display = 'block';
            } else {
                fileGroup.style.display = 'block';
                urlGroup.style.display = 'none';
            }
        };

        sourceTypeSelect.addEventListener('change', updateSourceFields);
        updateSourceFields();
    }
});
